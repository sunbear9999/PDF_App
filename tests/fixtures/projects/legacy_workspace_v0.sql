CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE pdfs (path TEXT PRIMARY KEY);
CREATE TABLE nodes (
    node_id TEXT PRIMARY KEY,
    quote TEXT,
    note TEXT,
    color TEXT,
    is_custom INTEGER,
    pdf_path TEXT,
    page_num INTEGER,
    manual_font_size INTEGER,
    x REAL,
    y REAL,
    width REAL,
    height REAL
);
CREATE TABLE edges (
    edge_id TEXT PRIMARY KEY,
    source_id TEXT,
    target_id TEXT,
    label TEXT,
    color TEXT
);

INSERT INTO pdfs (path) VALUES ('/tmp/legacy-source.pdf');
INSERT INTO nodes VALUES (
    'legacy-node', 'legacy quote', 'legacy note', '#224466', 0,
    '/tmp/legacy-source.pdf', 4, NULL, 5, 10, 180, 75
);
