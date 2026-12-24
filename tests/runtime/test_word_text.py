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
