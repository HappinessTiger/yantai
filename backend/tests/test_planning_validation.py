"""Planning diagnostics expose locations, never source text, and do not invent repairs."""
import copy
import json

import pytest
from pydantic import ValidationError
from pydantic_core import PydanticCustomError

from app.planning_schema import demo_document, parse_document, validate_document, validation_issues


def issues_for(document, model_output=False):
    with pytest.raises((ValidationError, json.JSONDecodeError)) as caught:
        if model_output:
            parse_document(json.dumps(document, ensure_ascii=False))
        else:
            validate_document(document)
    return validation_issues(caught.value)


def test_model_numeric_strings_normalize_only_at_model_boundary():
    document = demo_document()
    document['volumes'][0]['start_chapter'] = ' 1 '
    document['volumes'][0]['end_chapter'] = '03'
    document['volumes'][0]['chapters'][1]['number'] = '+2'
    document['regions'][2]['x'] = '3.25e1'
    document['regions'][2]['y'] = '.5'
    original = copy.deepcopy(document)

    # API/author saves keep their strict contract, including numeric field types.
    assert {issue['code'] for issue in issues_for(document)} == {'int_type', 'float_type'}
    result = parse_document('```json\n' + json.dumps(document, ensure_ascii=False) + '\n```')
    assert result['volumes'][0]['start_chapter'] == 1
    assert result['volumes'][0]['end_chapter'] == 3
    assert result['volumes'][0]['chapters'][1]['number'] == 2
    assert result['regions'][2]['x'] == 32.5
    assert result['regions'][2]['y'] == 0.5
    assert document == original


@pytest.mark.parametrize('value', ['1.0', '第一章', '1章', True, 1.5])
def test_model_boundary_does_not_guess_integer_fields(value):
    document = demo_document()
    document['volumes'][0]['chapters'][0]['number'] = value
    issue = issues_for(document, model_output=True)[0]
    assert issue['path'] == 'volumes[0].chapters[0].number'
    assert issue['code'] == 'int_type'


@pytest.mark.parametrize('value', ['NaN', 'Infinity', '1e999', '-1', '101', True])
def test_coordinate_normalization_keeps_finite_and_range_constraints(value):
    document = demo_document()
    document['regions'][2]['x'] = value
    issue = issues_for(document, model_output=True)[0]
    assert issue['path'] == 'regions[2].x'
    assert issue['code'] in {'float_type', 'finite_number', 'greater_than_equal', 'less_than_equal'}
    if value == '101':
        assert '100' in issue['message']


def test_json_syntax_reports_line_column_without_echoing_document():
    secret = 'sk-sensitive-test-input'
    raw = '{\n"title":"' + secret + '",\n"volumes": [}\n'
    with pytest.raises(json.JSONDecodeError) as caught:
        parse_document(raw)
    issues = validation_issues(caught.value)
    assert issues == [{'path': '$', 'code': 'json_invalid', 'message': 'JSON 语法错误：第 3 行，第 13 列；请检查逗号、引号和括号是否完整。'}]
    assert secret not in json.dumps(issues)


def test_missing_and_wrong_type_fields_have_readable_chapter_location():
    document = demo_document()
    del document['volumes'][0]['chapters'][2]['location_ids']
    document['regions'][1]['landmarks'] = 'a list was required'
    issues = issues_for(document)
    missing = next(issue for issue in issues if issue['code'] == 'missing')
    assert missing['path'] == 'volumes[0].chapters[2].location_ids'
    assert all(text in missing['message'] for text in ('第 1 卷', '第 3 章', '关联县', '缺少'))
    wrong_type = next(issue for issue in issues if issue['code'] == 'list_type')
    assert wrong_type['path'] == 'regions[1].landmarks'
    assert '第 2 个区域' in wrong_type['message']
    assert 'a list was required' not in json.dumps(issues)


@pytest.mark.parametrize(('mutation', 'code', 'path', 'message_parts'), [
    ('missing_chapter', 'plan_chapter_count', 'volumes[0].chapters', ('第 1 卷', '应有 3', '实际为 2')),
    ('chapter_order', 'plan_chapter_number', 'volumes[0].chapters[1].number', ('第 2 章', '应为 2', '实际为 3')),
    ('volume_gap', 'plan_volume_start', 'volumes[1].start_chapter', ('第 2 卷', '第 4 章', '第 5 章')),
    ('inverted_range', 'plan_volume_range', 'volumes[1].end_chapter', ('第 2 卷', '起始章号 4', '实际为 3')),
    ('too_many_planned_chapters', 'plan_first_volume_size', 'volumes[0].end_chapter', ('1–60', '61')),
    ('later_chapters', 'plan_chapter_number', 'volumes[1].chapters[0].number', ('第 2 卷', '应为 4', '实际为 5')),
    ('county_missing', 'plan_location_county', 'volumes[0].chapters[0].location_ids[0]', ('第 1 章', '不存在的区域')),
    ('county_is_state', 'plan_location_county', 'volumes[0].chapters[0].location_ids[0]', ('引用有效的县', '实际引用州')),
    ('county_duplicate', 'plan_location_duplicate', 'volumes[0].chapters[0].location_ids[1]', ('第 1 个关联县', '重复')),
    ('parent_missing', 'plan_region_parent', 'regions[3].parent_id', ('第 4 个区域', '有效的府', '不存在的区域')),
    ('parent_wrong_kind', 'plan_region_parent', 'regions[3].parent_id', ('第 4 个区域', '有效的府', '实际引用州')),
    ('state_parent', 'plan_region_parent_forbidden', 'regions[0].parent_id', ('第 1 个区域', 'null')),
    ('empty_state', 'plan_region_children', 'regions[4]', ('第 5 个区域', '1 个下级府', '0 个')),
    ('link_same', 'plan_link_same_county', 'links[0].to_id', ('第 1 条连接', '两个不同')),
    ('link_invalid', 'plan_link_county', 'links[0].from_id', ('起点县', '不存在的区域')),
])
def test_graph_diagnostics_locate_real_contradictions_without_repair(mutation, code, path, message_parts):
    document = demo_document()
    first = document['volumes'][0]
    if mutation == 'missing_chapter':
        first['chapters'].pop(1)
    elif mutation == 'chapter_order':
        first['chapters'][1]['number'] = 3
    elif mutation == 'volume_gap':
        document['volumes'][1]['start_chapter'] = 5
    elif mutation == 'inverted_range':
        document['volumes'][1]['end_chapter'] = 3
    elif mutation == 'too_many_planned_chapters':
        first['end_chapter'] = 61
    elif mutation == 'later_chapters':
        document['volumes'][1]['chapters'] = [copy.deepcopy(first['chapters'][0]) | {'id': 'later', 'number': 5}]
    elif mutation == 'county_missing':
        first['chapters'][0]['location_ids'] = ['sk-unknown-sensitive-reference']
    elif mutation == 'county_is_state':
        first['chapters'][0]['location_ids'] = [document['regions'][0]['id']]
    elif mutation == 'county_duplicate':
        first['chapters'][0]['location_ids'] *= 2
    elif mutation == 'parent_missing':
        document['regions'][3]['parent_id'] = 'sk-unknown-sensitive-reference'
    elif mutation == 'parent_wrong_kind':
        document['regions'][3]['parent_id'] = document['regions'][0]['id']
    elif mutation == 'state_parent':
        document['regions'][0]['parent_id'] = document['regions'][1]['id']
    elif mutation == 'empty_state':
        document['regions'].append(copy.deepcopy(document['regions'][0]) | {'id': 'state-empty'})
    elif mutation == 'link_same':
        document['links'][0]['to_id'] = document['links'][0]['from_id']
    elif mutation == 'link_invalid':
        document['links'][0]['from_id'] = 'sk-unknown-sensitive-reference'
    original = copy.deepcopy(document)
    issue = issues_for(document, model_output=True)[0]
    assert issue['code'] == code
    assert issue['path'] == path
    assert all(part in issue['message'] for part in message_parts)
    assert 'sk-unknown-sensitive-reference' not in json.dumps(issue)
    assert document == original


def test_duplicate_id_diagnostic_identifies_both_nodes_without_echoing_id():
    document = demo_document()
    secret = 'sk-sensitive-test-node-id'
    document['characters'][0]['id'] = secret
    document['volumes'][0]['chapters'][2]['id'] = secret
    with pytest.raises(ValidationError) as caught:
        validate_document(document)
    issue = validation_issues(caught.value)[0]
    assert issue['code'] == 'plan_duplicate_id'
    assert issue['path'] == 'volumes[0].chapters[2].id'
    assert all(text in issue['message'] for text in ('第 1 卷', '第 3 章', '第 1 个人物', '重复'))
    assert all(type(value) is int for value in caught.value.errors()[0]['ctx'].values())
    assert secret not in json.dumps(issue)


def test_unknown_keys_and_validation_values_are_redacted():
    document = demo_document()
    secret = 'sk-sensitive-test-key'
    document[secret] = {'api_key': secret}
    document['characters'][0]['personality'] = {'api_key': secret}
    issues = issues_for(document)
    assert len(issues) == 2
    assert secret not in json.dumps(issues)
    assert 'api_key' not in json.dumps(issues)
    assert next(issue for issue in issues if issue['code'] == 'extra_forbidden')['path'] == '[额外字段]'


def test_diagnostic_list_is_bounded_and_unknown_exceptions_never_echo_text():
    document = demo_document()
    document['characters'] = [{} for _ in range(12)]
    issues = issues_for(document)
    assert len(issues) == 20
    assert issues[-1]['code'] == 'issues_truncated'
    assert '先修复上述项目' in issues[-1]['message']
    for exc in (ValueError('sk-sensitive-test-error'), PydanticCustomError('sk-sensitive-test-error', 'sk-sensitive-test-error')):
        result = validation_issues(exc)
        assert result[0]['code'] == 'validation_error'
        assert 'sk-sensitive' not in json.dumps(result)


def test_missing_locations_remain_invalid_after_numeric_normalization():
    document = demo_document()
    chapter = document['volumes'][0]['chapters'][0]
    chapter['number'] = '1'
    chapter['location_ids'] = []
    issue = issues_for(document, model_output=True)[0]
    assert issue['code'] == 'too_short'
    assert issue['path'] == 'volumes[0].chapters[0].location_ids'
    assert '关联县' in issue['message']
    assert '至少需要 1 项' in issue['message']
