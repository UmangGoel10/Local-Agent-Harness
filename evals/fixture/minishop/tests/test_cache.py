import pytest

from minishop.cache import LRUCache


def test_evicts_least_recently_used():
    c = LRUCache(2)
    c.put("a", 1)
    c.put("b", 2)
    assert c.get("a") == 1  # "a" is now the most recently used
    c.put("c", 3)  # so "b" is evicted
    assert c.get("b") is None
    assert c.get("a") == 1 and c.get("c") == 3


def test_put_updates_existing():
    c = LRUCache(1)
    c.put("a", 1)
    c.put("a", 2)
    assert c.get("a") == 2 and len(c) == 1


def test_capacity_must_be_positive():
    with pytest.raises(ValueError):
        LRUCache(0)
