from minishop.text import slugify, truncate


def test_slugify_accents():
    assert slugify("Café Crème") == "cafe-creme"


def test_slugify_punctuation():
    assert slugify("  Hello, World!  ") == "hello-world"


def test_truncate():
    assert truncate("hello world", 8) == "hello w…"
    assert truncate("short", 10) == "short"
