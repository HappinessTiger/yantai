"""全书路线与州府县地图的统一文档；节点只含纯文本及有限坐标。"""
from __future__ import annotations

import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator
from pydantic_core import PydanticCustomError


NodeId = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Description = Annotated[str, StringConstraints(max_length=1800)]
ShortDescription = Annotated[str, StringConstraints(max_length=800)]


class PlanModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class PlanCharacter(PlanModel):
    id: NodeId
    name: Title
    personality: ShortDescription
    goal: ShortDescription


class ChapterRoute(PlanModel):
    id: NodeId
    number: int = Field(ge=1, le=100000)
    title: Title
    summary: Description
    goal: ShortDescription
    location_ids: list[NodeId] = Field(min_length=1, max_length=60)


class VolumeRoute(PlanModel):
    id: NodeId
    title: Title
    summary: Description
    start_chapter: int = Field(ge=1, le=100000)
    end_chapter: int = Field(ge=1, le=100000)
    chapters: list[ChapterRoute] = Field(max_length=1000)


class PlanRegion(PlanModel):
    id: NodeId
    name: Title
    kind: Literal['州', '府', '县']
    parent_id: NodeId | None
    description: Description
    x: float = Field(ge=0, le=100, allow_inf_nan=False)
    y: float = Field(ge=0, le=100, allow_inf_nan=False)
    landmarks: list[ShortDescription] = Field(max_length=12)


class PlanLink(PlanModel):
    id: NodeId
    from_id: NodeId
    to_id: NodeId
    kind: Literal['相邻', '道路', '水路']
    description: ShortDescription


class PlanDocument(PlanModel):
    title: Title
    premise: Description
    world_rules: list[ShortDescription] = Field(max_length=16)
    characters: list[PlanCharacter] = Field(max_length=12)
    volumes: list[VolumeRoute] = Field(min_length=1, max_length=8)
    regions: list[PlanRegion] = Field(min_length=3, max_length=60)
    links: list[PlanLink] = Field(max_length=100)

    @model_validator(mode='after')
    def validate_graph(self):
        seen = {}
        rows = [(row.id, kind, index, 0) for kind, group in enumerate((self.characters, self.volumes, self.regions, self.links)) for index, row in enumerate(group)]
        rows.extend((chapter.id, 4, index, volume_index) for volume_index, volume in enumerate(self.volumes) for index, chapter in enumerate(volume.chapters))
        for identity, kind, index, volume_index in rows:
            if identity in seen:
                previous_kind, previous_index, previous_volume = seen[identity]
                _graph_error('plan_duplicate_id', kind=kind, index=index, volume=volume_index,
                             previous_kind=previous_kind, previous_index=previous_index, previous_volume=previous_volume)
            seen[identity] = (kind, index, volume_index)
        regions = {region.id: region for region in self.regions}
        children = {region.id: [] for region in self.regions}
        for index, region in enumerate(self.regions):
            if region.kind == '州':
                if region.parent_id is not None:
                    _graph_error('plan_region_parent_forbidden', index=index)
            else:
                parent = regions.get(region.parent_id)
                required = '州' if region.kind == '府' else '府'
                if parent is None or parent.kind != required:
                    _graph_error('plan_region_parent', index=index, expected=_region_kind(required), actual=_region_kind(parent.kind if parent else None))
                children[parent.id].append(region.id)
        for index, region in enumerate(self.regions):
            if region.kind != '县' and not children[region.id]:
                _graph_error('plan_region_children', index=index, expected=_region_kind('府' if region.kind == '州' else '县'), actual=0)
        county_ids = {row.id for row in self.regions if row.kind == '县'}
        if not county_ids:
            _graph_error('plan_county_missing')
        next_chapter = 1
        for index, volume in enumerate(self.volumes):
            if volume.start_chapter != next_chapter:
                _graph_error('plan_volume_start', volume=index, expected=next_chapter, actual=volume.start_chapter)
            if volume.end_chapter < volume.start_chapter:
                _graph_error('plan_volume_range', volume=index, expected=volume.start_chapter, actual=volume.end_chapter)
            next_chapter = volume.end_chapter + 1
            if index == 0:
                expected_count = volume.end_chapter - volume.start_chapter + 1
                if not 1 <= expected_count <= 60:
                    _graph_error('plan_first_volume_size', actual=expected_count)
                if len(volume.chapters) != expected_count:
                    _graph_error('plan_chapter_count', volume=index, expected=expected_count, actual=len(volume.chapters), start=volume.start_chapter, end=volume.end_chapter)
            elif len(volume.chapters) > volume.end_chapter - volume.start_chapter + 1:
                _graph_error('plan_chapter_prefix_count', volume=index, expected=volume.end_chapter - volume.start_chapter + 1, actual=len(volume.chapters))
            for chapter_index, chapter in enumerate(volume.chapters):
                expected_number = volume.start_chapter + chapter_index
                if chapter.number != expected_number:
                    _graph_error('plan_chapter_number', volume=index, chapter=chapter_index, expected=expected_number, actual=chapter.number)
                locations = {}
                for location_index, identity in enumerate(chapter.location_ids):
                    if identity in locations:
                        _graph_error('plan_location_duplicate', volume=index, chapter=chapter_index, index=location_index, previous_index=locations[identity])
                    if identity not in county_ids:
                        region = regions.get(identity)
                        _graph_error('plan_location_county', volume=index, chapter=chapter_index, index=location_index, actual=_region_kind(region.kind if region else None))
                    locations[identity] = location_index
        for index, link in enumerate(self.links):
            if link.from_id == link.to_id:
                _graph_error('plan_link_same_county', index=index)
            for endpoint, identity in enumerate((link.from_id, link.to_id)):
                if identity not in county_ids:
                    region = regions.get(identity)
                    _graph_error('plan_link_county', index=index, endpoint=endpoint, actual=_region_kind(region.kind if region else None))
        size = len(self.model_dump_json())
        if size > 100000:
            _graph_error('plan_document_size', actual=size)
        return self


def validate_document(value):
    return (value if isinstance(value, PlanDocument) else PlanDocument.model_validate(value)).model_dump()


def parse_document(raw):
    value = raw.strip()
    if value.startswith('```') and value.endswith('```'):
        value = value.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
    document = json.loads(value)
    _normalize_model_numbers(document)
    return validate_document(document)


def _normalize_model_numbers(document):
    """Only the model-output boundary accepts numeric strings; author/API input stays strict."""
    if not isinstance(document, dict):
        return

    def integer(row, key):
        if isinstance(row, dict) and isinstance(row.get(key), str):
            value = row[key].strip()
            if re.fullmatch(r'[+-]?[0-9]+', value) and len(value) <= 12:
                row[key] = int(value)

    volumes = document.get('volumes')
    if isinstance(volumes, list):
        for volume in volumes:
            integer(volume, 'start_chapter')
            integer(volume, 'end_chapter')
            chapters = volume.get('chapters') if isinstance(volume, dict) else None
            if isinstance(chapters, list):
                for chapter in chapters:
                    integer(chapter, 'number')
    regions = document.get('regions')
    if isinstance(regions, list):
        for region in regions:
            if not isinstance(region, dict):
                continue
            for key in ('x', 'y'):
                value = region.get(key)
                if isinstance(value, str) and re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?', value.strip()):
                    # Non-finite and out-of-range values remain invalid in PlanRegion.
                    region[key] = float(value.strip())


def _graph_error(code, **context):
    # No document text/IDs enter exception context or the eventual diagnostic response.
    raise PydanticCustomError(code, '规划结构不符合要求', context)


def _region_kind(kind):
    return {'州': 0, '府': 1, '县': 2}.get(kind, 3)


_FIELD_LABELS = {
    'id': 'ID', 'title': '标题', 'premise': '故事主线', 'world_rules': '世界规则',
    'characters': '人物列表', 'name': '名称', 'personality': '人物性格', 'goal': '目标',
    'volumes': '分卷列表', 'start_chapter': '起始章号', 'end_chapter': '结束章号',
    'chapters': '逐章纲要', 'number': '章号', 'summary': '摘要', 'location_ids': '关联县',
    'regions': '地图区域', 'kind': '类型', 'parent_id': '上级区域', 'description': '说明',
    'x': '横坐标', 'y': '纵坐标', 'landmarks': '主要地点', 'links': '地图连接',
    'from_id': '起点县', 'to_id': '终点县', 'volume_id': '目标卷 ID',
}
_COLLECTION_LABELS = {'characters': '个人物', 'volumes': '卷', 'chapters': '章', 'regions': '个区域', 'links': '条连接', 'location_ids': '个关联县', 'world_rules': '条世界规则', 'landmarks': '个主要地点'}


def _safe_location(location):
    """Unknown object keys are user/model data too, so never echo them in a path."""
    return tuple(part if (isinstance(part, str) and part in _FIELD_LABELS) or (type(part) is int and 0 <= part <= 100000) else '?' for part in location)


def _path_and_label(location):
    location = _safe_location(location)
    path, labels, cursor = '', [], 0
    while cursor < len(location):
        part = location[cursor]
        if type(part) is int:
            path += f'[{part}]'
            labels.append(f'第 {part + 1} 项')
        else:
            path += ('.' if path else '') + (part if part != '?' else '[额外字段]')
            if cursor + 1 < len(location) and type(location[cursor + 1]) is int:
                index = location[cursor + 1]
                path += f'[{index}]'
                labels.append(f'第 {index + 1} {_COLLECTION_LABELS.get(part, "项")}')
                cursor += 1
            else:
                labels.append(_FIELD_LABELS.get(part, '额外字段'))
        cursor += 1
    return path or '$', ' / '.join(labels) or '规划文档'


def _context_number(context, key, default=0):
    value = context.get(key)
    return value if type(value) is int and 0 <= value <= 10000000 else default


def _graph_issue(code, context):
    """Render only our fixed codes and bounded numeric context; never exception messages."""
    n = lambda key, default=0: _context_number(context, key, default)
    volume, chapter, index = n('volume'), n('chapter'), n('index')
    actual, expected = n('actual'), n('expected')
    volume_path = ('volumes', volume)
    chapter_path = (*volume_path, 'chapters', chapter)
    region_names = ('州', '府', '县', '不存在的区域')
    region_name = lambda value: region_names[value] if value < len(region_names) else '无效区域'
    message, location = None, ()
    if code == 'plan_duplicate_id':
        def node(kind, item, parent):
            return ('volumes', parent, 'chapters', item, 'id') if kind == 4 else (('characters', 'volumes', 'regions', 'links')[kind] if kind < 4 else 'regions', item, 'id')
        location = node(n('kind'), index, volume)
        _, previous = _path_and_label(node(n('previous_kind'), n('previous_index'), n('previous_volume')))
        message = f'与{previous}重复；所有人物、卷、章节、区域和连接的 ID 必须唯一。'
    elif code == 'plan_region_parent_forbidden':
        location, message = ('regions', index, 'parent_id'), '州的上级区域必须为 null，不能设置父级。'
    elif code == 'plan_region_parent':
        location, message = ('regions', index, 'parent_id'), f'上级应为有效的{region_name(expected)}，实际引用{region_name(actual)}。'
    elif code == 'plan_region_children':
        location, message = ('regions', index), f'至少应有 1 个下级{region_name(expected)}，实际为 0 个。'
    elif code == 'plan_county_missing':
        location, message = ('regions',), '至少需要一条完整的州 → 府 → 县层级。'
    elif code == 'plan_volume_start':
        location, message = (*volume_path, 'start_chapter'), f'应从第 {expected} 章开始，实际从第 {actual} 章开始；卷章范围须连续且不重叠。'
    elif code == 'plan_volume_range':
        location, message = (*volume_path, 'end_chapter'), f'结束章号应不小于起始章号 {expected}，实际为 {actual}。'
    elif code == 'plan_first_volume_size':
        location, message = ('volumes', 0, 'end_chapter'), f'第一卷须包含 1–60 章，实际规划 {actual} 章；不会自动删减或补全章节。'
    elif code == 'plan_chapter_count':
        location, message = (*volume_path, 'chapters'), f'计划第 {n("start")}–{n("end")} 章，应有 {expected} 份逐章纲要，实际为 {actual} 份；未自动补全。'
    elif code == 'plan_chapter_number':
        location, message = (*chapter_path, 'number'), f'章号应为 {expected}，实际为 {actual}；本卷已展开章纲须从起始章连续排列，不能跳号或重复。'
    elif code == 'plan_chapter_prefix_count':
        location, message = (*volume_path, 'chapters'), f'本卷范围最多容纳 {expected} 份逐章纲要，实际为 {actual} 份，已超出卷范围。'
    elif code == 'plan_expansion_volume':
        location, message = ('volume_id',), '返回的目标卷 ID 与本次所选卷不一致，不能展开其他卷。'
    elif code == 'plan_expansion_count':
        location, message = ('chapters',), f'本批第 {n("start")}–{n("end")} 章应有 {expected} 份章纲，实际为 {actual} 份；不得省略或增加。'
    elif code == 'plan_expansion_number':
        location, message = ('chapters', index, 'number'), f'本批此项章号应为 {expected}，实际为 {actual}；须按本次指定范围连续追加。'
    elif code == 'plan_expansion_scope':
        location, message = ('volumes', volume), '批次展开只能追加指定章纲，不能修改已有章节、卷元数据、地图或其他规划内容。'
    elif code == 'plan_location_duplicate':
        location, message = (*chapter_path, 'location_ids', index), f'与本章第 {n("previous_index") + 1} 个关联县重复；地点引用不能重复。'
    elif code == 'plan_location_county':
        location, message = (*chapter_path, 'location_ids', index), f'必须引用有效的县，实际引用{region_name(actual)}；不会自动猜测地点。'
    elif code == 'plan_link_same_county':
        location, message = ('links', index, 'to_id'), '起点和终点引用了同一个县，连接必须位于两个不同的县之间。'
    elif code == 'plan_link_county':
        endpoint = 'from_id' if n('endpoint') == 0 else 'to_id'
        location, message = ('links', index, endpoint), f'必须引用有效的县，实际引用{region_name(actual)}。'
    elif code == 'plan_document_size':
        message = f'规划最多 100000 字符，实际为 {actual} 字符；请缩短节点说明。'
    if message is None:
        return None
    path, label = _path_and_label(location)
    return {'path': path, 'code': code, 'message': f'{label}：{message}'}


def validation_issues(exc) -> list[dict[str, str]]:
    """Safe, readable diagnostics. Never serialize inputs, arbitrary ctx, or repr(exc)."""
    if isinstance(exc, json.JSONDecodeError):
        return [{'path': '$', 'code': 'json_invalid', 'message': f'JSON 语法错误：第 {exc.lineno} 行，第 {exc.colno} 列；请检查逗号、引号和括号是否完整。'}]
    if not isinstance(exc, ValidationError):
        return [{'path': '$', 'code': 'validation_error', 'message': '规划文档格式不符合要求，无法完成校验。'}]
    issues = []
    simple_messages = {
        'missing': '缺少必填字段。', 'extra_forbidden': '不允许额外字段。',
        'model_type': '应为包含规划字段的 JSON 对象。', 'dict_type': '应为 JSON 对象。',
        'list_type': '应为 JSON 数组。', 'string_type': '应为文本字符串。',
        'int_type': '应为整数，不能使用小数、布尔值或非数字文本。',
        'float_type': '应为数值，不能使用布尔值或非数字文本。',
        'finite_number': '应为有限数值，不能使用 NaN 或无穷大。',
        'string_pattern_mismatch': 'ID 只能包含英文字母、数字、连字符和下划线。',
    }
    for error in exc.errors(include_url=False, include_context=True, include_input=False):
        code, context = error['type'], error.get('ctx') or {}
        graph_issue = _graph_issue(code, context)
        if graph_issue is not None:
            issues.append(graph_issue)
            continue
        location = _safe_location(error.get('loc') or ())
        path, label = _path_and_label(location)
        message = simple_messages.get(code)
        if code in ('string_too_short', 'too_short'):
            unit = '字符' if code == 'string_too_short' else '项'
            message = f'至少需要 {_context_number(context, "min_length")} {unit}。'
        elif code in ('string_too_long', 'too_long'):
            unit = '字符' if code == 'string_too_long' else '项'
            message = f'最多允许 {_context_number(context, "max_length")} {unit}。'
        elif code in ('greater_than_equal', 'less_than_equal'):
            relation, key = ('大于或等于', 'ge') if code == 'greater_than_equal' else ('小于或等于', 'le')
            bound = context.get(key)
            bound = int(bound) if type(bound) in (int, float) and 0 <= bound <= 10000000 and int(bound) == bound else 0
            message = f'数值应{relation} {bound}。'
        elif code == 'literal_error':
            message = '区域类型只允许“州”“府”“县”。' if location and location[0] == 'regions' else '连接类型只允许“相邻”“道路”“水路”。'
        if message is None:
            code, message = 'validation_error', '字段格式不符合规划要求。'
        issues.append({'path': path, 'code': code, 'message': f'{label}：{message}'})
    if len(issues) > 20:
        issues = issues[:19] + [{'path': '$', 'code': 'issues_truncated', 'message': '其余问题请先修复上述项目后再检查。'}]
    return issues or [{'path': '$', 'code': 'validation_error', 'message': '规划文档格式不符合要求。'}]


def demo_document():
    return validate_document({
        'title': '雨夜来信 · 固定示例规划', 'premise': '固定示例，不调用 AI：林见循着旧账册的线索，查清来信的缘由。',
        'world_rules': ['地点采用虚构州府县作为示意，不对应实测边界。', '信件中的预言尚未证实，角色推测不等于真相。'],
        'characters': [{'id': 'char-linjian', 'name': '林见', 'personality': '细心、习惯核对异常', 'goal': '保护旧账册并查清来信'}, {'id': 'char-chen', 'name': '陈叔', 'personality': '沉默谨慎', 'goal': '守住与旧账册有关的约定'}],
        'volumes': [
            {'id': 'volume-1', 'title': '第一卷：雨夜来信', 'summary': '从一封信进入旧账册的秘密。以下是计划，尚未发生。', 'start_chapter': 1, 'end_chapter': 3, 'chapters': [
                {'id': 'chapter-1', 'number': 1, 'title': '明日的信', 'summary': '灰衣人来取账册，林见决定核对收据。', 'goal': '建立疑问与人物选择', 'location_ids': ['county-qinghe']},
                {'id': 'chapter-2', 'number': 2, 'title': '渡口旧账', 'summary': '计划沿旧收据追查渡口，线索仍待正文确认。', 'goal': '找到可核验的线索', 'location_ids': ['county-qinghe', 'county-baihe']},
                {'id': 'chapter-3', 'number': 3, 'title': '另一封回信', 'summary': '计划让人物面临是否公开账册的抉择。', 'goal': '完成第一阶段变化', 'location_ids': ['county-baihe']},
            ]},
            {'id': 'volume-2', 'title': '第二卷：回声', 'summary': '追查账册背后的旧事，逐步核对来信的来源。', 'start_chapter': 4, 'end_chapter': 12, 'chapters': []},
        ],
        'regions': [
            {'id': 'state-yun', 'name': '云州', 'kind': '州', 'parent_id': None, 'description': '固定示例的虚构州域。', 'x': 50, 'y': 20, 'landmarks': ['南北两条商路']},
            {'id': 'prefecture-lin', 'name': '临川府', 'kind': '府', 'parent_id': 'state-yun', 'description': '沿河的商旅府域。', 'x': 50, 'y': 40, 'landmarks': ['府城码头']},
            {'id': 'county-qinghe', 'name': '清河县', 'kind': '县', 'parent_id': 'prefecture-lin', 'description': '旧书店所在县。', 'x': 30, 'y': 65, 'landmarks': ['旧书店', '东街']},
            {'id': 'county-baihe', 'name': '白河县', 'kind': '县', 'parent_id': 'prefecture-lin', 'description': '沿河上游，保留渡口旧档。', 'x': 70, 'y': 55, 'landmarks': ['白河渡口', '旧档房']},
        ],
        'links': [{'id': 'link-river', 'from_id': 'county-qinghe', 'to_id': 'county-baihe', 'kind': '水路', 'description': '沿河客船可达，仅作小说地理示意。'}],
    })
