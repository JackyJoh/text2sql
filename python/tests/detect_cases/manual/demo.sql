-- Manual check file for .sql: the whole file is one chunk. Each comment says what the NEXT statement should get.
-- (comments are not part of a statement's range: the lens sits on the first SQL line)

-- lens expected below
SELECT id, name
FROM users
WHERE id = 1;

-- lens expected below (semicolon inside a string)
SELECT * FROM t WHERE a = 'x;y';

-- lens expected below (escaped quote)
SELECT * FROM t WHERE a = 'it''s; ok';

-- lens expected below (comment markers inside a string)
SELECT '--;' AS a, '/*' AS b FROM t;

-- lens expected below (nested comment with semicolons)
SELECT a FROM t /* outer /* inner; */ still; comment */ WHERE x = 1;

-- lens expected below (dollar-quoted body, ONE statement)
UPDATE t SET body = $b$
  line one;
  line two;
$b$ WHERE id = 1;

-- 2 lenses expected on the next line
SELECT 1 FROM a; DELETE FROM a WHERE x = 1;

;;   ;
-- no lens for the empty statements above

-- ideal (should tier): one lens for the whole trigger, none inside it
CREATE TRIGGER trg AFTER INSERT ON t
BEGIN
  UPDATE c SET n = n + 1 WHERE id = NEW.id;
  INSERT INTO log(x) VALUES (1);
END;

-- ideal (should tier): lens on the INSERT; BEGIN/COMMIT are transaction control
BEGIN;
INSERT INTO t (a) VALUES (1);
COMMIT;
