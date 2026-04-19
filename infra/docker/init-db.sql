-- Create a separate database for MLflow so it doesn't share
-- alembic_version with the voyage API database.
CREATE DATABASE mlflow;
GRANT ALL PRIVILEGES ON DATABASE mlflow TO voyage;
