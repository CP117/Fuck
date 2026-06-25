"""Phase 26.18.c — input-tolerance helper tests."""
from __future__ import annotations

import pytest

from app.utils.input_tolerance import (
    loose_bool,
    loose_int,
    normalize_market,
    normalize_search_query,
    normalize_symbol,
)


@pytest.mark.parametrize('raw,expected', [
    ('AAPL', 'AAPL'),
    ('aapl', 'AAPL'),
    ('  AAPL  ', 'AAPL'),
    ('  a a p l  ', 'AAPL'),  # internal spaces are stripped via whitelist
    ('BRK.B', 'BRK.B'),
    ('rds-a', 'RDS-A'),
    ('eth-usd', 'ETH-USD'),
    ('^gspc', '^GSPC'),
    ('aapl%20', 'AAPL'),
    ('aapl+', 'AAPL'),  # plus is space in URL-encoding
    (b'AAPL', 'AAPL'),
    (None, ''),
    ('', ''),
    ('   ', ''),
    ('@@@', ''),
    ('drop table users; --', 'DROPTABLEUSERS--'),  # `-` is whitelisted (RDS-A); the rest is stripped
])
def test_normalize_symbol(raw, expected):
    assert normalize_symbol(raw) == expected


@pytest.mark.parametrize('raw,expected', [
    ('stocks', 'stocks'),
    ('stock', 'stocks'),
    ('STOCK', 'stocks'),
    ('  Stocks  ', 'stocks'),
    ('equity', 'stocks'),
    ('equities', 'stocks'),
    ('us', 'stocks'),
    ('crypto', 'crypto'),
    ('Crypto', 'crypto'),
    ('cryptos', 'crypto'),
    ('cryptocurrency', 'crypto'),
    ('coins', 'crypto'),
    ('options', 'stocks'),  # unknown -> default
    ('', 'stocks'),
    (None, 'stocks'),
])
def test_normalize_market(raw, expected):
    assert normalize_market(raw) == expected


def test_normalize_market_custom_default():
    assert normalize_market('xyz', default='crypto') == 'crypto'


@pytest.mark.parametrize('raw,expected', [
    (True, True),
    (False, False),
    ('true', True),
    ('True', True),
    ('TRUE', True),
    ('yes', True),
    ('Y', True),
    ('on', True),
    ('1', True),
    (1, True),
    ('false', False),
    ('FALSE', False),
    ('no', False),
    ('off', False),
    ('0', False),
    (0, False),
    ('', False),  # explicit falsy
    ('garbage', False),  # default
    (None, False),
])
def test_loose_bool(raw, expected):
    assert loose_bool(raw) == expected


def test_loose_bool_custom_default():
    assert loose_bool('maybe', default=True) is True
    assert loose_bool(None, default=True) is True


@pytest.mark.parametrize('raw,expected', [
    ('42', 42),
    (' 42 ', 42),
    ('1,000', 1000),
    ('+5', 5),
    (-3, -3),
    ('3.7', 0),  # float-as-string fails int(); falls back to default
    (3.7, 3),
    (True, 1),
    (False, 0),
    ('', 0),
    (None, 0),
    ('abc', 0),
])
def test_loose_int(raw, expected):
    assert loose_int(raw) == expected


def test_loose_int_bounds():
    assert loose_int('500', lo=0, hi=100) == 100
    assert loose_int('-50', lo=0, hi=100) == 0
    assert loose_int('50', lo=0, hi=100) == 50


@pytest.mark.parametrize('raw,expected', [
    ('apple', 'apple'),
    ('  apple  ', 'apple'),
    ('apple    inc', 'apple inc'),
    ('  apple\t\tinc\n ', 'apple inc'),
    ('apple%20inc', 'apple inc'),
    ('', ''),
    (None, ''),
])
def test_normalize_search_query(raw, expected):
    assert normalize_search_query(raw) == expected


def test_normalize_search_query_max_len():
    long = 'x' * 200
    out = normalize_search_query(long, max_len=10)
    assert len(out) == 10
    assert out == 'x' * 10
