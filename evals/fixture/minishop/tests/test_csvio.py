from minishop.csvio import load_products, parse_line


def test_parse_plain():
    assert parse_line("A1,Mug,9.99,kitchen") == ["A1", "Mug", "9.99", "kitchen"]


def test_parse_quoted_comma():
    assert parse_line('A1,"Mug, large",9.99,') == ["A1", "Mug, large", "9.99", ""]


def test_parse_escaped_quote():
    assert parse_line('A2,"12"" pizza",9.99,food') == ["A2", '12" pizza', "9.99", "food"]


def test_load_products():
    text = 'sku,name,price,tags\nA1,"Mug, large",9.99,kitchen|gift\nB2,Pen,0.5,\n'
    ps = load_products(text)
    assert [(p.sku, p.name, p.price_cents, p.tags) for p in ps] == [
        ("A1", "Mug, large", 999, ["kitchen", "gift"]),
        ("B2", "Pen", 50, []),
    ]
