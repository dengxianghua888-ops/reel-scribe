"""The words of a transcript put together as they are written, and measured as they are read."""

import pytest

import synthetic_media  # noqa: F401  (puts runtime/ on the path)
import word_text


def joined(texts, language=''):
    words = [{'text': t} for t in texts]
    return word_text.joiner(words, language)(words)


@pytest.mark.parametrize(
    ('texts', 'language', 'text'),
    [
        (['Hello', 'there'], 'en', 'Hello there'),
        ([' Hello', ' there', '.'], 'en', 'Hello there.'),
        (['Hello ', ' there'], 'en', 'Hello there'),
        ([' some', ' un', 'usual', ' news'], 'en', 'some unusual news'),  # these bring their own spaces
        (['Well', ',', 'it', "'s", 'a', 'state', '-of', '-the', '-art', '(', 'new', ')', 'one'], 'en', None),
        (['20', '24', 'was', 'fine'], 'en-US', '20 24 was fine'),
        (['do', "n't", 'stop'], 'en', "don't stop"),
        (["l'", 'homme', 'est', 'là'], 'fr', "l'homme est là"),
        (['Привет', 'всем'], 'ru', 'Привет всем'),
        (['안녕하세요', '여러분'], 'ko', '안녕하세요 여러분'),
        (['大家', '好'], 'zh', '大家好'),
        (['今日', 'は', 'AI', 'の', '話'], 'ja', '今日はAIの話'),
        (['聊', 'machine', 'learning', '和', 'GPT', '4'], 'zh-CN', '聊machine learning和GPT4'),
        (['用', 'A', 'I', '在', '20', '24', '年'], 'zh', '用AI在2024年'),
        (['大家', '好', 'OK'], 'auto', '大家好OK'),  # a language nobody knows: the script says it
        (['one', '好', 'two', 'three'], '', 'one好two three'),
    ],
)
def test_words_are_joined_the_way_their_language_writes_them(texts, language, text):
    assert joined(texts, language) == (text or "Well, it's a state-of-the-art (new) one")


def test_a_line_is_measured_in_full_width_characters():
    assert word_text.width('大家好') == 3
    assert word_text.width('Hello there') == 5.5
    assert word_text.width('“AI”时代') == 5
    assert word_text.width('') == 0


def test_what_is_said_leaves_out_spaces_punctuation_and_case():
    assert word_text.spoken(' 嗯，') == '嗯' and word_text.spoken('“Well…”') == 'well'
    assert word_text.spoken("it's  AI!") == 'it s ai' and word_text.spoken(' -- ') == ''
    assert word_text.spoken('ม้า') != word_text.spoken('มา')  # the marks of a script belong to the word


@pytest.mark.parametrize(
    ('text', 'only'),
    [
        *((t, True) for t in ('嗯', ' 嗯', '嗯，', '嗯。', '嗯嗯', '那个，嗯……', 'Um,', 'um uh', 'uh, um 嗯', 'so me')),
        *((t, False) for t in ('', '，', '嗯好', '那个人', '那', 'umbrella', 'some', 'umuh', '就')),
    ],
)
def test_a_phrase_of_nothing_but_fillers_is_told_however_it_is_written(text, only):
    assert word_text.nothing_but(['嗯', '那个', 'um', 'uh', 'so', 'me', '，'])(text) is only
    assert word_text.nothing_but([])(text) is False
