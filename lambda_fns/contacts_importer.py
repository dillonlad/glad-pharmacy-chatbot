import os
import sys
from urllib.parse import quote_plus

import pandas as pd
from sqlalchemy import create_engine, insert, select
from sqlalchemy.orm import Session

# Run from the repo: use the API's models.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from database.models import Conversations

# CONFIGURATION
EXCEL_PATH = "C:\\Users\\Dillon\\OneDrive\\Documents\\Patient list.xlsx"  # Update this
DB_CONFIG = {
    'host': '',
    'user': '',
    'password': '',
    'database': '',
    'port': 3306,
}

def format_phone_number(raw):
    if pd.isna(raw) or str(raw).lower() == 'x':
        return None
    raw = str(raw).strip()
    if raw.startswith('1') or raw == '':
        return None
    return '44' + raw

def phone_exists(session: Session, phone_number):
    stmt = select(Conversations.id).where(Conversations.phone_number == phone_number).limit(1)
    return session.execute(stmt).first() is not None

def main():
    # Read the Excel file skipping the first row (empty)
    df = pd.read_excel(EXCEL_PATH, header=None, skiprows=1)

    engine = create_engine(
        "mysql+mysqlconnector://{user}:{password}@{host}:{port}/{database}".format(
            **{**DB_CONFIG, "user": quote_plus(DB_CONFIG["user"]), "password": quote_plus(DB_CONFIG["password"])}
        )
    )
    session = Session(engine)

    for _, row in df.iterrows():
        surname = str(row[0]).strip() if not pd.isna(row[0]) else ''
        firstname = str(row[1]).strip() if not pd.isna(row[1]) else ''
        middlename = str(row[2]).strip() if not pd.isna(row[2]) else ''
        dob = str(row[3]).strip() if not pd.isna(row[3]) else ''
        phone1_raw = row[4]
        phone2_raw = row[5]
        email = str(row[6]).strip() if not pd.isna(row[6]) else ''

        phone1 = format_phone_number(phone1_raw)
        phone2 = format_phone_number(phone2_raw)

        chosen_phone = None

        if phone1 and not phone_exists(session, phone1):
            chosen_phone = phone1
        elif phone2 and not phone_exists(session, phone2):
            chosen_phone = phone2
        else:
            print("Skipping")
            continue  # Skip row if both phones are invalid or exist

        profile_name = f"{firstname} {surname}".strip()
        display_name = f"{firstname} {surname} {dob}".strip()

        session.execute(insert(Conversations).values(
            phone_number=chosen_phone,
            profile_name=profile_name,
            display_name=display_name,
            preference=2,
            active=1,
        ))
        session.commit()

    session.close()
    engine.dispose()
    print("Import complete.")

if __name__ == "__main__":
    main()
