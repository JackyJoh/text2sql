// Manual check file. "lens expected above" = an Explain lens must sit above the line the statement starts on.
const id = 1;
const table = "users";

const a = "SELECT * FROM orders WHERE total > 10";
// lens expected above

const b = `SELECT * FROM ${table} WHERE id = ${id} AND name = ${"x"}`;
// lens expected above

const c = `
  SELECT id
  FROM users
  WHERE id = ${id};

  DELETE FROM users WHERE id = 2;
`;
// 2 lenses expected: SELECT line and DELETE line

// nested template literal: ONE lens for the outer query only
const d = `SELECT * FROM t WHERE a = ${`${`${id}`}`} AND b = 1`;
// lens expected above

// tokenization traps: lens must still appear on the next line
const re = /"/; const e = "SELECT a FROM t";
// lens expected above (on the previous line)

// don't be fooled by apostrophes in comments
const f = 'SELECT a FROM t';
// lens expected above

/* SELECT * FROM users  <- block comment, no lens */
// SELECT * FROM users  <- line comment, no lens

// non-SQL strings: no lens
const label = "Select an option";
const del = "Delete";
const u = "https://example.com/select?from=a&update=b";
// no lens in this block

// judgment calls (should tier): ideally a lens
const g = sql`VALUES (${id}), (${id})`;
const h = /* language=sql */ "VALUES (1), (2)";
// lens ideally above each line

// judgment call: ideally NO lens
const hint = "Select an item from the list";

// broken code below: lenses above must survive
const broken = "oops
const ok = "DELETE FROM t WHERE a = 1";
// lens expected above
function (( {
