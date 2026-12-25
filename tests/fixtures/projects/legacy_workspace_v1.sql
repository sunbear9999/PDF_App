CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE pdfs (path TEXT PRIMARY KEY);
CREATE TABLE highlights (
    id TEXT PRIMARY KEY,
    doc_id TEXT,
    page_num INTEGER,
    rect_coords TEXT,
    text_content TEXT,
    note_content TEXT,
    color TEXT
);
CREATE TABLE workspaces (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE nodes (
    id TEXT PRIMARY KEY,
    highlight_id TEXT,
    workspace_id INTEGER,
    quote TEXT,
    note_text TEXT,
    color TEXT,
    is_custom INTEGER,
    pdf_path TEXT,
    page_num INTEGER,
    manual_font_size INTEGER,
    x REAL,
    y REAL,
    width REAL,
    height REAL,
    node_origin TEXT,
    is_verified INTEGER,
    original_text TEXT,
    embedding_vector TEXT,
    node_type_id TEXT
);
CREATE TABLE edges (
    edge_id TEXT PRIMARY KEY,
    source_id TEXT,
    target_id TEXT,
    label TEXT,
    color TEXT,
    weight INTEGER,
    workspace_id INTEGER
);

INSERT INTO pdfs (path) VALUES ('/tmp/source.pdf');
INSERT INTO workspaces (id, name) VALUES (1, 'Main Board');
INSERT INTO nodes VALUES (
    'n1', 'h1', 1, 'quoted text', 'note text', '#112233', 0,
    '/tmp/source.pdf', 2, NULL, 10, 20, 210, 90,
    'ai', 0, 'note text', NULL, 'workspace.node.quote'
);
INSERT INTO nodes VALUES (
    'n2', NULL, 1, '', 'claim text', '#445566', 1,
    NULL, NULL, NULL, 40, 60, 220, 100,
    'human', 1, 'claim text', NULL, 'workspace.node.text'
);
INSERT INTO edges VALUES ('e1', 'n1', 'n2', 'supports maybe', '#999999', 3, 1);
