"""补印接口的输入解析。格式问题抛 ReprintInputError（映射为 400）。"""


class ReprintInputError(ValueError):
    """请求正文结构或字段格式有误。"""


def require_text(payload, name: str) -> str:
    value = payload.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ReprintInputError(f'{name} 须为非空字符串')
    return value


def require_paper_ids(payload) -> list[str]:
    value = payload.get('paper_ids')
    if not isinstance(value, list) or len(value) != 3:
        raise ReprintInputError('paper_ids 须为恰含三个原纸号的数组')
    papers = []
    for item in value:
        if not isinstance(item, str) or not item.strip() or item in ('.', '..'):
            raise ReprintInputError('原纸号须为非空字符串')
        papers.append(item)
    if len(set(papers)) != 3:
        raise ReprintInputError('补印组须含三张不同原纸')
    return papers


def require_screens(payload) -> list[dict]:
    value = payload.get('screens')
    if not isinstance(value, list) or not value:
        raise ReprintInputError('screens 须为至少一件实物的数组')
    screens = []
    seen = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {'screen_id', 'plate_id'}:
            raise ReprintInputError('每件网版须且仅须含 screen_id 与 plate_id')
        screen_id = item['screen_id']
        plate_id = item['plate_id']
        if not isinstance(screen_id, str) or not screen_id.strip() or screen_id in ('.', '..'):
            raise ReprintInputError('screen_id 须为非空字符串')
        if not isinstance(plate_id, str) or not plate_id.strip() or plate_id in ('.', '..'):
            raise ReprintInputError('plate_id 须为非空字符串')
        if screen_id in seen:
            raise ReprintInputError(f'实物号重复：{screen_id}')
        seen.add(screen_id)
        screens.append({'screen_id': screen_id, 'plate_id': plate_id})
    return screens


def require_screen_ids(payload) -> list[str]:
    value = payload.get('screen_ids')
    if not isinstance(value, list):
        raise ReprintInputError('screen_ids 须为数组')
    ids = []
    seen = set()
    for item in value:
        if not isinstance(item, str) or not item.strip() or item in ('.', '..'):
            raise ReprintInputError('screen_id 须为非空字符串')
        if item in seen:
            raise ReprintInputError(f'实物号重复：{item}')
        seen.add(item)
        ids.append(item)
    return ids


def require_grant(payload) -> dict:
    grant = payload.get('grant')
    if not isinstance(grant, dict):
        raise ReprintInputError('grant 须为完整领件对象')
    group_id = require_text(grant, 'group_id')
    paper_id = require_text(grant, 'paper_id')
    if not isinstance(grant.get('screens'), list) or not grant['screens']:
        raise ReprintInputError('领件须至少含一件获准实物')
    screens = []
    seen = set()
    for item in grant['screens']:
        if not isinstance(item, dict) or set(item) != {'screen_id', 'plate_id'}:
            raise ReprintInputError('领件实物须且仅须含 screen_id 与 plate_id')
        screen_id, plate_id = item['screen_id'], item['plate_id']
        if not isinstance(screen_id, str) or not screen_id.strip() or screen_id in ('.', '..'):
            raise ReprintInputError('screen_id 须为非空字符串')
        if not isinstance(plate_id, str) or not plate_id.strip() or plate_id in ('.', '..'):
            raise ReprintInputError('plate_id 须为非空字符串')
        if screen_id in seen:
            raise ReprintInputError(f'实物号重复：{screen_id}')
        seen.add(screen_id)
        screens.append({'screen_id': screen_id, 'plate_id': plate_id})
    return {'group_id': group_id, 'paper_id': paper_id, 'screens': screens}
