deploy:
	./bin/deploy $(env) $(ref) $(confirm)
health:
	./bin/health $(env)
rollback:
	./bin/rollback $(env)
migration:
	alembic revision -m "$(name)"
migrate:
	alembic upgrade head
migrate-sql:
	alembic upgrade head --sql
