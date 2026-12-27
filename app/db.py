import hashlib, json, os, secrets, sqlite3
from contextlib import contextmanager

PATH = os.getenv("DB_PATH", "tomato.db")
DEMO_KEY = os.getenv("DEMO_KEY", "tk-demo-local")

def h(s): return hashlib.sha256(s.encode()).hexdigest()

@contextmanager
def db():
    c = sqlite3.connect(PATH, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        with c: yield c
    finally: c.close()

def init():
    with db() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS teams(id INTEGER PRIMARY KEY,name TEXT UNIQUE,key_hash TEXT UNIQUE,budget REAL,spent REAL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS routes(alias TEXT PRIMARY KEY,targets TEXT);
        CREATE TABLE IF NOT EXISTS prompts(name TEXT,version INTEGER,content TEXT,live INTEGER DEFAULT 0,PRIMARY KEY(name,version));
        CREATE TABLE IF NOT EXISTS cache(k TEXT PRIMARY KEY,v TEXT,expires REAL);
        CREATE TABLE IF NOT EXISTS queue(id INTEGER PRIMARY KEY,payload TEXT);
        CREATE TABLE IF NOT EXISTS traces(id INTEGER PRIMARY KEY,payload TEXT);
        CREATE TABLE IF NOT EXISTS evals(id INTEGER PRIMARY KEY,status TEXT,spec TEXT,result TEXT);
        CREATE TABLE IF NOT EXISTS down(provider TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS refunds(order_id TEXT PRIMARY KEY,amount REAL);
        """)
        c.execute("INSERT OR IGNORE INTO teams(name,key_hash,budget) VALUES('demo',?,5)", (h(DEMO_KEY),))
        for alias, t in {"smart": ["openai","anthropic","gemini","groq","openrouter","mock:mock-large","mock-backup:mock-small"],
                         "fast": ["groq","gemini","mock:mock-small","mock-backup:mock-small"]}.items():
            c.execute("INSERT OR IGNORE INTO routes VALUES(?,?)", (alias, json.dumps(t)))
        c.execute("INSERT OR IGNORE INTO prompts VALUES('refund-agent',1,?,1)",
                  ("You resolve Tomato refunds. Always look up the order first. Refund only via the tool.",))
        c.execute("INSERT OR IGNORE INTO prompts VALUES('refund-agent',2,?,0)",
                  ("You resolve Tomato refunds. Look up the order, then refund via the tool or escalate. Be brief and kind.",))
