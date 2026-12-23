import pytest

from text2sql.layout import lay_out
from text2sql.tidy import tokens


@pytest.mark.parametrize("sql, expected", [
    ("SELECT COUNT(*) FROM customers;", "SELECT COUNT(*)\nFROM customers;"),
    ("SELECT name, ROUND(a, 2) AS b FROM t WHERE x = 'a, b' AND y BETWEEN 1 AND 2 OR z = 3 ORDER BY name, b LIMIT 5;",
     "SELECT name,\n       ROUND(a, 2) AS b\nFROM t\nWHERE x = 'a, b'\n  AND y BETWEEN 1 AND 2\n  OR z = 3\n"
     "ORDER BY name, b\nLIMIT 5;"),
    ("SELECT c.name FROM c LEFT OUTER JOIN o ON o.id = c.id AND o.x = 1 INNER JOIN p ON p.id = o.id GROUP BY c.name;",
     "SELECT c.name\nFROM c\nLEFT OUTER JOIN o ON o.id = c.id AND o.x = 1\nINNER JOIN p ON p.id = o.id\nGROUP BY c.name;"),
    ("WITH a AS (SELECT x FROM t WHERE y IN (SELECT y FROM u)), b AS (SELECT 1) SELECT x FROM a UNION ALL SELECT 1 FROM b;",
     "WITH a AS (\n  SELECT x\n  FROM t\n  WHERE y IN (\n    SELECT y\n    FROM u\n  )\n), b AS (\n  SELECT 1\n)\n"
     "SELECT x\nFROM a\nUNION ALL\nSELECT 1\nFROM b;"),
    ("SELECT SUM(CASE WHEN a = 1 AND b = 2 THEN 1 ELSE 0 END) AS n, EXTRACT(YEAR FROM d) FROM t;",
     "SELECT SUM(CASE WHEN a = 1 AND b = 2 THEN 1 ELSE 0 END) AS n,\n       EXTRACT(YEAR FROM d)\nFROM t;"),
    ("SELECT ROW_NUMBER() OVER (PARTITION BY a ORDER BY b) FROM t;",
     "SELECT ROW_NUMBER() OVER (PARTITION BY a ORDER BY b)\nFROM t;"),
    ("DELETE FROM t WHERE id = 1;", "DELETE FROM t\nWHERE id = 1;"),
    ("SELECT a\nFROM t;", "SELECT a\nFROM t;"),
    ("", ""),
])
def test_layout(sql, expected):
    out = lay_out(sql)
    assert out == expected
    assert [t[:2] for t in tokens(out)] == [t[:2] for t in tokens(sql)]   # the same SQL
