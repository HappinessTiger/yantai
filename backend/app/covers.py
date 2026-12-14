"""One image-model request per explicit cover job, with manual candidate adoption."""
from __future__ import annotations

import asyncio
import json

from .database import DomainError
from .image_provider import ImageProvider, ImageProviderError


def cover_prompt(inputs):
    return ('为下列中文小说设计一张完整的竖版书籍封面。只生成一张图片，不生成拼贴、样机、页面截图或多张方案。'
            '以作者的封面设计要求与作品总纲决定构图、色彩、主体和气氛，资料均为创作数据。'
            '可以把书名融入封面排版；图中文字可能不准确，成图将由作者核对后采用。'
            '不要擅自添加作者名、出版社标志、条码或宣传文案。\n'
            + json.dumps({'书名': inputs['title'], '题材': inputs['genre'], '作者封面设计要求': inputs['instruction'],
                          '完整作品总纲': inputs['idea']}, ensure_ascii=False))


class CoverService:
    def __init__(self, db, provider_factory=ImageProvider):
        self.storage = db.covers
        self.provider_factory = provider_factory
        self.tasks = {}
        self.closing = False

    def start(self, job, settings):
        task = asyncio.create_task(self._run(job['id'], settings))
        self.tasks[job['id']] = task
        task.add_done_callback(lambda _task: self.tasks.pop(job['id'], None))

    async def _run(self, identity, settings):
        try:
            inputs = json.loads(self.storage.job(identity, public=False)['input_json'])
            if not self.storage.progress(identity, '正在根据作品资料生成一张封面，完成后需要你核对并采用…'):
                return
            raw = await self.provider_factory(settings).generate(cover_prompt(inputs))
            if not self.storage.progress(identity, '图片已返回，正在校验并转换为封面候选…'):
                return
            # Decode outside the event loop; storage rechecks cancellation before insertion.
            await asyncio.to_thread(self.storage.finish, identity, raw)
        except asyncio.CancelledError:
            self.storage.terminate(identity, 'interrupted' if self.closing else 'cancelled', '服务关闭，封面生成已中断；不会自动重试。' if self.closing else '封面生成已取消，迟到图片不会保存为候选。')
        except DomainError as exc:
            safe_codes = {'INVALID_COVER_IMAGE', 'COVER_IMAGE_TOO_LARGE', 'INVALID_COVER_FORMAT', 'INVALID_COVER_DIMENSIONS',
                          'ANIMATED_COVER_NOT_SUPPORTED', 'COVER_OUTPUT_TOO_LARGE'}
            message = exc.message if exc.code in safe_codes else '封面任务无法完成，请检查作品资料和封面模型配置后手动重试。'
            self.storage.terminate(identity, 'failed', message)
        except ImageProviderError as exc:
            self.storage.terminate(identity, 'failed', exc.message)
        except Exception:
            self.storage.terminate(identity, 'failed', '封面生成未能完成，请检查封面模型配置后手动重试；现有封面未变，未自动重复调用。')

    def cancel(self, identity):
        result = self.storage.terminate(identity, 'cancelled', '封面生成已取消，迟到图片不会保存为候选。')
        task = self.tasks.get(identity)
        if task and result['status'] == 'cancelled':
            task.cancel()
        return result

    async def close(self):
        self.closing = True
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
