import os
import sys
from urllib.parse import quote_plus

import boto3
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

# Run from the repo: use the API's models.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from database.models import Voicemails

# -------- CONFIGURATION -------- #
# MySQL configuration
MYSQL_HOST = ''
MYSQL_PORT = 3306
MYSQL_USER = ''
MYSQL_PASSWORD = ''
MYSQL_DATABASE = ''

# AWS S3 configuration
S3_BUCKET_NAME = 'glad-voicemail'
AWS_REGION = 'eu-west-2'
# -------------------------------- #

def fetch_filenames():
    """Fetch filenames from voicemails table where read = 1"""
    engine = create_engine(
        f"mysql+pymysql://{quote_plus(MYSQL_USER)}:{quote_plus(MYSQL_PASSWORD)}@{MYSQL_HOST}:{MYSQL_PORT}/{MYSQL_DATABASE}"
    )

    try:
        with Session(engine) as session:
            stmt = select(Voicemails.filename).where(
                Voicemails.read == 1,
                Voicemails.created < func.now() - text("INTERVAL 7 DAY"),
            )
            return list(session.scalars(stmt))
    finally:
        engine.dispose()

def delete_s3_objects(filenames):
    """Delete objects from S3 using the list of filenames"""
    s3 = boto3.client(
        's3',
        region_name=AWS_REGION,
    )

    objects_to_delete = [{'Key': key} for key in filenames]
    if not objects_to_delete:
        print("No files to delete.")
        return

    response = s3.delete_objects(
        Bucket=S3_BUCKET_NAME,
        Delete={'Objects': objects_to_delete}
    )
    print("Deleted objects:", response.get('Deleted', []))
    if 'Errors' in response:
        print("Errors:", response['Errors'])

def main():
    filenames = fetch_filenames()
    print(f"Found {len(filenames)} files to delete.")
    delete_s3_objects(filenames)

if __name__ == '__main__':
    main()
