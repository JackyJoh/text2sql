CREATE TABLE customers (
  id bigint PRIMARY KEY,
  name text NOT NULL,
  email text NOT NULL,
  country text,  -- e.g. 'United States', 'Germany', 'Japan'
  created_at date NOT NULL
);
CREATE TABLE products (
  id bigint PRIMARY KEY,
  name text NOT NULL,
  category text,  -- e.g. 'Footwear', 'Outdoor', 'Electronics'
  price numeric NOT NULL,
  stock integer NOT NULL
);
CREATE TABLE orders (
  id bigint PRIMARY KEY,
  customer_id bigint NOT NULL REFERENCES customers(id),
  status text NOT NULL,  -- e.g. 'paid', 'shipped', 'cancelled'
  created_at date NOT NULL
);
CREATE TABLE order_items (
  id bigint PRIMARY KEY,
  order_id bigint NOT NULL REFERENCES orders(id),
  product_id bigint NOT NULL REFERENCES products(id),
  quantity integer NOT NULL,
  unit_price numeric NOT NULL
);
