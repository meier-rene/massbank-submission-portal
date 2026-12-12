from app.db.session import DATABASE_URL, engine

print(f"SQLite database: {DATABASE_URL}")

with engine.connect() as conn:
    print("SQLite connection successful")