PY=backend/.venv/bin/python
export DATABASE_URL?=sqlite:///./dev.db
PG_URL=postgresql+psycopg://$(USER)@localhost/p27_event
PORT?=8127

setup:
	python3 -m venv backend/.venv
	$(PY) -m pip install -r backend/requirements.txt
	[ -f backend/.env ] || cp backend/.env.example backend/.env

# SQLite dev/test
migrate:
	cd backend && ../backend/.venv/bin/alembic -c alembic.ini upgrade head

seed:
	cd backend && DATABASE_URL=$(DATABASE_URL) ../backend/.venv/bin/python scripts/seed.py

serve:
	cd backend && DATABASE_URL=$(DATABASE_URL) ../backend/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port $(PORT)

test:
	cd backend && ../backend/.venv/bin/python -m pytest tests/ -q

# PostgreSQL event hosting (uses backend/.env automatically)
serve-pg:
	./start.sh $(PORT)

seed-pg:
	cd backend && DATABASE_URL=$(PG_URL) ../backend/.venv/bin/python scripts/seed.py

migrate-pg:
	cd backend && DATABASE_URL=$(PG_URL) ../backend/.venv/bin/alembic -c alembic.ini upgrade head

backup-pg:
	./scripts/backup.sh
