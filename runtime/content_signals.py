#!/usr/bin/env python3
"""content-signal-extract (docs/multi-style/07-atomic-increments.md §二): signals on a word transcript.

Two kinds of signal, both anchored to word IDs and source times:

  rule    numeric (an explicit number plus a unit) and spec_pair (a known attribute name right
          before such a number, or "从 A 到 B" after one; when A and B use different units each keeps its
          own and the pair's unit is empty). Deterministic regular expressions over the
          transcript text; vague amounts ("三十多年", "大约 5 公斤") are kept with approximate=true and
          lower confidence; dates ("2023年") and ordinals ("第3个") are not numbers. Each occurrence is
          its own signal, so a value said at the start and again later gives two.
  model   claim, turn, quote, limitation, emphasis_word, chapter_boundary and the other observation
          types. A model reads the prompt from observation_prompt() and answers with
          content-observations/1; validate_observations() binds the answer to the transcript (known,
          contiguous word IDs, the transcript's hash, a model identity) and turns it into signals.
          They stay candidates: source "model", the model's own confidence, never "checked".

Internal (visibility: internal): plain runtime functions, not in registry/skills.json, the router pool
or run_operation's dispatch during the freeze. Signals are observations, not edit decisions.
Precision and recall against human annotation are not measured here (09 chapter signal truth set).
"""

import json
import re
import unicodedata
from fractions import Fraction

from word_text import joiner

RULE_TYPES = ('numeric', 'spec_pair')
MODEL_TYPES = (
    'list_item',
    'step',
    'quote',
    'comparison',
    'turn',
    'question',
    'claim',
    'example',
    'story_beat',
    'emotion_peak',
    'humor',
    'product_mention',
    'chapter_boundary',
    'emphasis_word',
    'limitation',
    'price_offer',
)
MODEL_HINTS = {
    'claim': '可以独立成句的观点或主张（不是事实陈述）',
    'turn': '论述的转折处，如“但是”“其实”“不过”引出的反转',
    'quote': '值得单独放大的一句原话，短而完整',
    'limitation': '说话人主动讲的限制、条件、缺点或例外',
    'emphasis_word': '说话人明显加重或值得强调的一个词（1–4 个词 ID）',
    'chapter_boundary': '话题切换处，新话题的头几个词',
    'question': '说话人提出的问题（含设问）',
    'example': '举例',
    'comparison': '两者对比',
    'story_beat': '个人经历或故事的叙述',
    'humor': '幽默、玩笑',
    'emotion_peak': '情绪最强处；fields.arousal 给 0–1 的强度',
    'step': '操作或流程中的一步',
    'list_item': '列举中的一项',
    'product_mention': '提到具体产品或品牌',
    'price_offer': '价格或优惠信息',
}
SENTENCE_END = '。！？!?；;…'
TRIM = ' \t\n，。！？、；：,.!?;:"“”\'‘’…（）()《》'

DIGITS = {'零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
SMALL = {'十': 10, '百': 100, '千': 1000}
PLACE = {
    '百': 100,
    '千': 1000,
    '万': 10_000,
    '亿': 100_000_000,
}  # a bare digit after one of these is the next place down
CN = '零〇一二两三四五六七八九十百千万亿'
UNITS = {
    'measure': [
        '毫安时',
        '千瓦时',
        '平方公里',
        '平方米',
        '万像素',
        '摄氏度',
        '毫安',
        '千瓦',
        '毫米',
        '厘米',
        '公里',
        '千米',
        '英寸',
        '平米',
        '公顷',
        '毫升',
        '公斤',
        '千克',
        '赫兹',
        '分贝',
        '像素',
        'mAh',
        'kWh',
        '瓦',
        '米',
        '寸',
        '亩',
        '升',
        '克',
        '斤',
        '吨',
        '帧',
        '倍',
        '度',
        'GB',
        'TB',
        'MB',
        'kg',
        'km',
        'cm',
        'mm',
        'ml',
        'Hz',
        'fps',
    ],
    'money': ['块钱', '美元', '美金', '欧元', '日元', '港币', '台币', '元', '块'],
    'percent': ['个百分点', '%', '％'],
    'time': ['个小时', '个月', '秒钟', '分钟', '小时', '星期', '世纪', '秒', '天', '周', '年', '岁'],
    'count': [
        '个国家',
        '个人',
        '万人',
        '个',
        '次',
        '人',
        '名',
        '位',
        '家',
        '场',
        '件',
        '项',
        '种',
        '条',
        '部',
        '篇',
        '本',
        '张',
        '台',
        '辆',
        '座',
        '所',
        '只',
        '支',
        '队',
        '届',
        '枚',
        '首',
        '集',
        '期',
    ],
}
KIND = {u: k for k, units in UNITS.items() for u in units}
AMBIGUOUS = ('块', '度', '倍')  # 两块（钱或块状）、三度（温度或次数）
UNIT_RE = '|'.join(sorted(map(re.escape, KIND), key=len, reverse=True))
ARABIC = r'\d+(?:,\d{3})*(?:\.\d+)?'
CN_NUM = rf'[{CN}]+(?:点[零〇一二三四五六七八九]+[万亿]?)?'  # 一点五万: a decimal may carry 万 or 亿
# A minus sign: 零下 or 负 before the number, or a hyphen-like dash that does not follow a digit (5-10度 is a range).
SIGN = rf'零下|负|(?<![0-9{CN}])[-−－]'
PRE = '大约|大概|差不多|将近|接近|超过|约'  # an approximate amount: lower confidence, never shown as exact
NUMERIC = re.compile(
    rf'(?P<pre>{PRE})?\s*(?P<sign>{SIGN})?\s*'
    rf'(?:(?P<arabic>{ARABIC})(?P<mult>[万亿千百])??|(?P<cn>{CN_NUM}))\s*(?P<approx>多|余|来|几)?\s*'
    rf'(?P<unit>{UNIT_RE})(?P<post>左右)?'
)
PERCENT_WORD = re.compile(
    rf'(?P<pre>{PRE})?\s*(?P<sign>{SIGN})?\s*百分之(?P<pnum>{ARABIC}|{CN_NUM})(?P<approx>多|几)?'
    rf'(?:\s*(?P<post>左右))?'
)
SPEC_LABELS = (
    '重量',
    '体重',
    '身高',
    '高度',
    '长度',
    '宽度',
    '厚度',
    '尺寸',
    '屏幕',
    '面积',
    '容量',
    '电池',
    '续航',
    '功率',
    '电压',
    '速度',
    '时速',
    '温度',
    '价格',
    '售价',
    '定价',
    '成本',
    '预算',
    '收入',
    '营收',
    '利润',
    '销量',
    '销售额',
    '产量',
    '人口',
    '年龄',
    '距离',
    '里程',
    '排量',
    '油耗',
    '内存',
    '存储',
    '像素',
    '分辨率',
    '帧率',
    '刷新率',
    '亮度',
    '频率',
    '时长',
    '寿命',
    '保质期',
    '工期',
    '票价',
    '学费',
    '工资',
    '月薪',
    '年薪',
    '房价',
    '租金',
    '利率',
    '增长率',
    '增速',
    '占比',
    '比例',
    '成功率',
    '准确率',
    '覆盖率',
)
LABEL = re.compile(
    r'(?P<label>'
    + '|'.join(sorted(SPEC_LABELS, key=len, reverse=True))
    + r')(?:的)?(?:是|为|有|达到|达|在|约|大约|大概|只有|高达|超过|就是)?\s*(?:从\s*)?$'
)
RANGE_LINK = re.compile(r'^\s*(?:提升|提高|增加|增长|降低|下降|减少|缩短|延长|变成|涨|降|升)?到\s*$')


class SignalError(ValueError):
    pass


def _norm_char(c):
    n = unicodedata.normalize('NFKC', c)
    return n if len(n) == 1 else c


def joined(words):
    """(text, owner): the transcript as one string (width-normalized char by char) and each char's word index."""
    text, owner = [], []
    for i, w in enumerate(words):
        for c in w['text']:
            text.append(_norm_char(c))
            owner.append(i)
    return ''.join(text), owner


def cn_number(s):
    """Value of a Chinese numeral (一百八十七, 三亿五千万, 一点五, 一点五万, 二零二三, 一万五), or None. As spoken, a digit right
    after 百, 千, 万 or 亿 counts in the next place down: 一万五 is 15000, 三千五 3500 (一万零五 is 10005)."""
    if not s or any(c not in CN + '点' for c in s):
        return None
    if '点' in s:
        whole, frac = s.split('点', 1)
        head = cn_number(whole) if whole else 0
        mult = {'万': 10_000, '亿': 100_000_000}.get(frac[-1:], 1)
        frac = frac[:-1] if mult > 1 else frac
        if head is None or not frac or any(c not in DIGITS for c in frac):
            return None
        tenths = ''.join(str(DIGITS[c]) for c in frac)
        return float((Fraction(head) + Fraction(int(tenths), 10 ** len(tenths))) * mult)
    if all(c in DIGITS for c in s) and len(s) > 1:
        # digit by digit for three or more (二零二三); two digits are a vague range (七八个, 三五年)
        return int(''.join(str(DIGITS[c]) for c in s)) if len(s) > 2 else None
    total, section, number = 0, 0, None
    for c in s:
        if c in DIGITS:
            number = DIGITS[c]
        elif c in SMALL:
            section += (1 if number is None else number) * SMALL[c]
            number = None
        elif c == '万':
            total += (section + (number or 0)) * 10_000
            section, number = 0, None
        elif c == '亿':
            total = (total + section + (number or 0)) * 100_000_000
            section, number = 0, None
    if number and len(s) > 1 and s[-2] in PLACE:
        number *= PLACE[s[-2]] // 10
    return total + section + (number or 0)


def _fmt(value):
    if isinstance(value, float) and not value.is_integer():
        return f'{value:.6g}'
    return str(int(value))


def _span(words, owner, a, b):
    ids = sorted(set(owner[a:b]))
    return ids, [round(words[ids[0]]['start'] * 1000), round(words[ids[-1]]['end'] * 1000)]


def _number(m):
    """(number, value text, digits) for a NUMERIC or PERCENT_WORD match, or None."""
    if m.groupdict().get('arabic'):
        number = float(m['arabic'].replace(',', ''))
        number = int(number) if number.is_integer() else number
        mult = {'万': 10_000, '亿': 100_000_000, '千': 1000, '百': 100}.get(m['mult'] or '', 1)
        return number * mult, m['arabic'] + (m['mult'] or ''), 'arabic'
    raw = m.groupdict().get('cn') or m.groupdict().get('pnum')
    if re.fullmatch(ARABIC, raw or ''):
        return float(raw.replace(',', '')), raw, 'arabic'
    value = cn_number(raw)
    return None if value is None else (value, _fmt(value), 'cn')


def rule_signals(transcript, source_id):
    """(signals, report): numeric and spec_pair signals over a word-transcript/1, in transcript order."""
    words = transcript['words']
    text, owner = joined(words)
    found, skipped = [], {'date': 0, 'ordinal': 0, 'generic-count': 0, 'unparsed': 0}
    for m in NUMERIC.finditer(text):
        parsed = _number(m)
        if parsed is None:
            skipped['unparsed'] += 1
            continue
        number, value, digits = parsed
        unit, kind = m['unit'], KIND[m['unit']]
        start = m.start('arabic') if m['arabic'] else m.start('cn')
        before = text[max(0, start - 1) : start]
        if before and (before in CN + '点.' or before.isdigit()):
            skipped['unparsed'] += 1  # the tail of a longer numeral the pattern could not take whole (一点五百万元)
            continue
        if before == '第':
            skipped['ordinal'] += 1
            continue
        if (
            unit == '年'
            and m['approx'] is None
            and (
                1000 <= number <= 2100
                or text[m.end('unit') : m.end('unit') + 1] == '代'
                or (m['arabic'] or '').startswith('0')
            )
        ):
            skipped['date'] += 1  # 2023年、90年代、08年
            continue
        if digits == 'cn' and (number == 1 or (number < 10 and kind == 'count')):
            skipped['generic-count'] += 1  # 一个、两个、有一天、一度、一块儿: everyday words, not figures
            continue
        if digits == 'arabic':
            confidence = {'measure': 0.95, 'money': 0.95, 'percent': 0.95, 'time': 0.9, 'count': 0.85}[kind]
        elif kind in ('measure', 'money', 'percent'):
            confidence = 0.6 if unit in AMBIGUOUS and number < 10 else 0.9
        else:
            confidence = 0.8 if number >= 10 else 0.6
        approximate = bool(m['pre'] or m['approx'] or m['post'])
        if approximate:
            confidence = min(confidence, 0.7)
        if digits == 'cn' and m['approx']:
            value = m['cn']  # 十几、三十多: keep the vague amount as spoken
        if m['sign']:  # 零下5摄氏度、-15%: the sign is part of the value, never dropped
            number, value = -number, '-' + value
        found.append(
            {
                'a': m.start() if m['pre'] else (m.start('sign') if m['sign'] else start),
                'b': m.end(),
                'number': number,
                'fields': {
                    'value': value + (m['approx'] or ''),
                    'unit': unit,
                    'kind': kind,
                    'approximate': approximate,
                    'number': number,
                },
                'confidence': confidence,
            }
        )
    for m in PERCENT_WORD.finditer(text):
        parsed = _number(m)
        if parsed is None:
            skipped['unparsed'] += 1
            continue
        number, value, digits = parsed
        # The same rules as the digits above: 负百分之十五 keeps its sign, 大约百分之十五左右 and 百分之三十多 are approximate.
        approximate = bool(m['pre'] or m['approx'] or m['post'])
        if digits == 'cn' and m['approx']:
            value = m['pnum']
        if m['sign']:
            number, value = -number, '-' + value
        lead = len(m.group()) - len(m.group().lstrip())
        found.append(
            {
                'a': m.start() + lead,
                'b': m.end(),
                'number': number,
                'fields': {
                    'value': value + (m['approx'] or ''),
                    'unit': '%',
                    'kind': 'percent',
                    'approximate': approximate,
                    'number': number,
                },
                'confidence': 0.7 if approximate else 0.9,
            }
        )
    found.sort(key=lambda f: (f['a'], f['b']))
    signals, k = [], 0
    for f in found:
        ids, rng = _span(words, owner, f['a'], f['b'])
        k += 1
        signals.append(
            {
                'id': f'num-{k:03d}',
                'type': 'numeric',
                'text': text[f['a'] : f['b']].strip(),
                'fields': f['fields'],
                'evidence': {'source_id': source_id, 'word_ids': [words[i]['id'] for i in ids], 'source_range_ms': rng},
                'source': 'rule',
                'confidence': f['confidence'],
            }
        )
    pairs, used = [], set()
    for n, f in enumerate(found):
        if n in used or f['fields']['kind'] == 'count':
            continue
        window = max(0, f['a'] - 12)
        label = LABEL.search(text[window : f['a']])
        if not label:
            continue
        a, b, value, unit = window + label.start(), f['b'], f['fields']['value'], f['fields']['unit']
        approximate, confidence = f['fields']['approximate'], 0.9
        nxt = found[n + 1] if n + 1 < len(found) else None
        if nxt and RANGE_LINK.match(text[f['b'] : nxt['a']]) and nxt['fields']['kind'] == f['fields']['kind']:
            if nxt['fields']['unit'] == unit:
                value = f'{value} → {nxt["fields"]["value"]}'
            else:  # 从1公斤降到800克: each end keeps its own unit, the shared one stays empty
                value, unit = f'{value}{unit} → {nxt["fields"]["value"]}{nxt["fields"]["unit"]}', ''
            b = nxt['b']
            approximate = approximate or nxt['fields']['approximate']
            used.add(n + 1)
        if approximate:
            confidence = 0.7
        ids, rng = _span(words, owner, a, b)
        pairs.append(
            {
                'type': 'spec_pair',
                'text': text[a:b].strip(),
                'fields': {'label': label['label'], 'value': value, 'unit': unit, 'approximate': approximate},
                'evidence': {'source_id': source_id, 'word_ids': [words[i]['id'] for i in ids], 'source_range_ms': rng},
                'source': 'rule',
                'confidence': confidence,
            }
        )
    for k, pair in enumerate(pairs, 1):
        pair['fields']['index'] = k - 1
        signals.append({'id': f'spec-{k:03d}', **pair})
    return signals, {'numeric': len(found), 'spec_pair': len(pairs), 'skipped': skipped}


# ---------------------------------------------------------------- sentences


def sentences(words, pause_s=0.5):
    """[(first index, last index)]: split after sentence punctuation or before a pause of pause_s or more."""
    out, first = [], 0
    for i, w in enumerate(words):
        last = i == len(words) - 1
        ends = w['text'].strip()[-1:] in SENTENCE_END if w['text'].strip() else False
        gap = (words[i + 1]['start'] - w['end']) if not last else 0
        if last or ends or gap >= pause_s:
            out.append((first, i))
            first = i + 1
    return out


def clean(text):
    return text.strip(TRIM)


# ---------------------------------------------------------------- model observations


def observation_prompt(transcript, transcript_sha256, types=MODEL_TYPES):
    """The prompt a model answers with content-observations/1 for this transcript."""
    words = transcript['words']
    lines = []
    for a, b in sentences(words):
        lines.append(' '.join(f'[{w["id"]}]{w["text"].strip()}' for w in words[a : b + 1]))
    hints = '\n'.join(f'- {t}：{MODEL_HINTS.get(t, "")}' for t in types)
    return (
        f"""下面是一段中文口播的逐词转写，每个词前的方括号里是它的词 ID。请标出其中的内容信号，供包装排版参考。

信号类型：
{hints}

要求：
- 只用下面出现过的词 ID；每条信号的 word_ids 必须是转写里连续的一段，从信号的第一个词到最后一个词；
- 没有就不标，不要为凑数而标；同一处可以属于不同类型，各写一条；
- confidence 是你自己对这条判断的把握（0–1），不确定就写低；
- 数字与单位不用标（另有规则抽取）。

只输出一个 JSON 对象，不要其他文字：
{{"schema": "content-observations/1", "transcript_sha256": "{transcript_sha256}", "model_identity": "<你的模型名与版本>",
 "observations": [{{"type": "claim", "word_ids": ["...", "..."], "confidence": 0.8}}]}}

转写：
"""
        + '\n'.join(lines)
        + '\n'
    )


def parse_answer(stdout):
    """content-observations/1 from a host's stdout: the JSON itself, a host wrapper whose "result" holds it, or the
    last fenced or bare JSON object in free text."""
    candidates = [stdout]
    try:
        outer = json.loads(stdout)
        if isinstance(outer, dict) and isinstance(outer.get('result'), str):
            candidates.insert(0, outer['result'])
        elif isinstance(outer, dict) and outer.get('schema') == 'content-observations/1':
            return outer
    except ValueError:
        pass
    for text in candidates:
        for block in reversed(
            re.findall(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.S) + [text[text.find('{') : text.rfind('}') + 1]]
        ):
            try:
                doc = json.loads(block)
            except ValueError:
                continue
            if isinstance(doc, dict) and doc.get('schema') == 'content-observations/1':
                return doc
    raise SignalError('OBSERVATIONS_NOT_FOUND: no content-observations/1 object in the answer')


def validate_observations(doc, transcript, transcript_sha256, source_id):
    """(signals, issues). Rejects the whole answer for a wrong schema, transcript hash or missing model identity;
    drops single observations with unknown types, unknown or non-contiguous word IDs, or a bad confidence."""
    if not isinstance(doc, dict) or doc.get('schema') != 'content-observations/1':
        raise SignalError('OBSERVATIONS_SCHEMA')
    if doc.get('transcript_sha256') != transcript_sha256:
        raise SignalError('OBSERVATIONS_TRANSCRIPT_MISMATCH: the answer is for another transcript')
    identity = doc.get('model_identity')
    if not isinstance(identity, str) or not identity.strip() or identity.strip().startswith('<'):
        raise SignalError('OBSERVATIONS_MODEL_IDENTITY_REQUIRED')
    words = transcript['words']
    index = {w['id']: i for i, w in enumerate(words)}
    signals, issues, seen, join = [], [], set(), joiner(words, transcript.get('language', ''))
    for n, item in enumerate(doc.get('observations') or []):
        kind, ids, confidence = item.get('type'), item.get('word_ids'), item.get('confidence')
        problem = None
        if kind not in MODEL_TYPES:
            problem = f'type {kind!r} is not a model observation type'
        elif not isinstance(ids, list) or not ids or any(i not in index for i in ids):
            problem = 'unknown or missing word IDs'
        elif [index[i] for i in ids] != list(range(index[ids[0]], index[ids[0]] + len(ids))):
            problem = 'word IDs are not one contiguous run in transcript order'
        elif kind == 'emphasis_word' and len(ids) > 4:
            problem = 'emphasis_word spans more than 4 words'
        elif not isinstance(confidence, (int, float)) or isinstance(confidence, bool) or not 0 <= confidence <= 1:
            problem = 'confidence must be a number in 0..1'
        elif (kind, tuple(ids)) in seen:
            problem = 'duplicate'
        if problem:
            issues.append({'observation': n, 'type': kind, 'problem': problem})
            continue
        seen.add((kind, tuple(ids)))
        first, last = words[index[ids[0]]], words[index[ids[-1]]]
        signal = {
            'type': kind,
            'text': clean(join(words[index[i]] for i in ids)),
            'evidence': {
                'source_id': source_id,
                'word_ids': list(ids),
                'source_range_ms': [round(first['start'] * 1000), round(last['end'] * 1000)],
            },
            'source': 'model',
            'model_identity': identity.strip(),
            'confidence': round(float(confidence), 3),
        }
        fields = item.get('fields')
        if isinstance(fields, dict):
            kept = {k: v for k, v in fields.items() if isinstance(k, str) and isinstance(v, (str, int, float, bool))}
            if (
                kind == 'emotion_peak'
                and 'arousal' in kept
                and not (isinstance(kept['arousal'], (int, float)) and 0 <= kept['arousal'] <= 1)
            ):
                kept.pop('arousal')
            if kept:
                signal['fields'] = kept
        signals.append(signal)
    signals.sort(key=lambda s: (index[s['evidence']['word_ids'][0]], s['type']))
    return [{'id': f'obs-{k:03d}', **s} for k, s in enumerate(signals, 1)], issues


def extract(transcript, transcript_sha256, source_id, observations=None):
    """All signals for one transcript: rule signals plus validated model observations (if any)."""
    signals, report = rule_signals(transcript, source_id)
    report['model'] = {'observations': 0, 'kept': 0, 'issues': [], 'model_identity': None}
    if observations is not None:
        model, issues = validate_observations(observations, transcript, transcript_sha256, source_id)
        signals += model
        report['model'] = {
            'observations': len(observations.get('observations') or []),
            'kept': len(model),
            'issues': issues,
            'model_identity': observations.get('model_identity'),
        }
    return signals, report
