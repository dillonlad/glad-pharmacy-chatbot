import os
from urllib.parse import quote_plus

import boto3
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

# Database Configuration from Environment Variables
DB_HOST = os.getenv("DB_HOST")
DB_USER = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")
DB_NAME = os.getenv("DB_NAME")
SSL_ROOT = "/var/task/eu-west-2-bundle.pem"

# Fetch RDS Auth Token
def get_auth_token():
    client = boto3.client('rds', region_name="eu-west-2")
    token = client.generate_db_auth_token(
        DBHostname=DB_HOST,
        Port=3306,
        DBUsername=DB_USER,
        Region=os.getenv("AWS_REGION")
    )
    return token

# Created once per Lambda container and reused across invocations.
engine = create_engine(
    f"mysql+pymysql://{quote_plus(DB_USER or '')}:{quote_plus(DB_PASSWORD or '')}@{DB_HOST}:3306/{DB_NAME}",
    pool_pre_ping=True,  # the container can sit idle long enough for RDS to drop the connection
    pool_recycle=3600,
    #connect_args={"ssl": {"ca": SSL_ROOT}},  # Ensure you have the CA bundle for SSL connection
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

def get_db_session() -> Session:
    return SessionLocal()
