import json
import uuid
import requests
from fastapi import Depends, HTTPException, Security
from fastapi.security import HTTPBearer, APIKeyHeader
from pydantic_settings import BaseSettings
import jwt
from jwt.algorithms import RSAAlgorithm
import boto3

from cognito_user import CognitoUser
from staff_records import ADMIN_GROUP, BRANCHES
from sqlalchemy.orm import Session

from database import get_db

# Cognito Configuration
class CognitoSettings(BaseSettings):

    class Config:
        env_prefix = "cognito_"
        case_sensitive = False

    userpool_id: str
    region: str
    app_client_id: str
    algorithms: list[str] = ["RS256"]
    lambda_api_key: str
    # Local development only: lets the "test" group in. Set cognito_allow_test_group=true in
    # .vscode/launch.json; never set it on the live API.
    allow_test_group: bool = False
    # Shared logins used on the shop PCs (Cognito usernames, comma separated). Someone using one has to
    # say who they are when they write something that's signed, such as a voicemail note.
    shop_accounts: str = "lowdhampharmacy,calvertonpharmacy,testuser"

# Being able to sign in isn't enough to use the API: staff must be in one of these Cognito groups,
# and not in the removed group (people who have left). New branches go in staff_records.BRANCHES.
STAFF_GROUPS = {*BRANCHES, ADMIN_GROUP}
TEST_GROUP = "test"  # only counts when cognito_allow_test_group is on
REMOVED_GROUP = "removed"

security = HTTPBearer()
_SHOP_SUBS: dict = {}  # filled by CognitoClient.shop_account_subs
header_scheme = APIKeyHeader(name="x-access-key")

class CognitoClient:

    def __init__(self):
        self._settings = CognitoSettings()
        self._client = boto3.client("cognito-idp", region_name=self._settings.region)

    @property
    def public_keys(self):
        url = f"https://cognito-idp.{self._settings.region}.amazonaws.com/{self._settings.userpool_id}/.well-known/jwks.json"
        response = requests.get(url)
        return {key["kid"]: key for key in response.json()["keys"]}
    
    @property
    def allowed_groups(self):
        return STAFF_GROUPS | {TEST_GROUP} if self._settings.allow_test_group else STAFF_GROUPS

    @property
    def token_settings(self):
        return {
            "algorithms":self._settings.algorithms,
            "audience":self._settings.app_client_id,
            "issuer":f"https://cognito-idp.{self._settings.region}.amazonaws.com/{self._settings.userpool_id}",
        }
    
    @property
    def shop_usernames(self) -> set[str]:
        return {name.strip().lower() for name in self._settings.shop_accounts.split(",") if name.strip()}

    def shop_account_subs(self) -> set[str]:
        """The shop accounts' Cognito subs. They never change, so they're looked up once per pool."""
        key = (self._settings.userpool_id, self._settings.shop_accounts)
        if key not in _SHOP_SUBS:
            subs = set()
            for username in self.shop_usernames:
                try:
                    attrs = self._client.admin_get_user(UserPoolId=self._settings.userpool_id, Username=username)
                except self._client.exceptions.UserNotFoundException:
                    continue
                subs.update(a["Value"] for a in attrs.get("UserAttributes", []) if a["Name"] == "sub")
            _SHOP_SUBS[key] = subs
        return _SHOP_SUBS[key]

    def admin_get_user(self, email):
        return self._client.admin_get_user(UserPoolId=self._settings.userpool_id, Username=email)

    def admin_list_groups_for_user(self, email):
        return self._client.admin_list_groups_for_user(UserPoolId=self._settings.userpool_id, Username=email)
    
    def _list_all(self, operation, **kwargs):
        """Every page of a user listing, as one response. Cognito returns at most 60 users a page."""
        pages = self._client.get_paginator(operation).paginate(UserPoolId=self._settings.userpool_id, **kwargs)
        return {"Users": [user for page in pages for user in page["Users"]]}

    def create_user(self, email, password, full_name):
        """
        Create a staff login and return the new user. The password is temporary: Cognito makes them
        choose their own the first time they sign in. No email is sent.
        """
        # The pool signs people in by email as an alias, so the username itself can't be an email.
        return self._client.admin_create_user(
            UserPoolId=self._settings.userpool_id,
            Username=str(uuid.uuid4()),
            TemporaryPassword=password,
            MessageAction="SUPPRESS",
            UserAttributes=[
                {"Name": "email", "Value": email},
                {"Name": "email_verified", "Value": "true"},  # needed to sign in with the email
                {"Name": "name", "Value": full_name},
            ],
        )["User"]

    def add_user_to_group(self, username, group_name):
        self._client.admin_add_user_to_group(
            UserPoolId=self._settings.userpool_id, Username=username, GroupName=group_name,
        )

    def delete_user(self, username):
        self._client.admin_delete_user(UserPoolId=self._settings.userpool_id, Username=username)

    def list_users_in_group(self, group_name):

        try:
            return self._list_all("list_users_in_group", GroupName=group_name)
        except self._client.exceptions.InternalErrorException as e:
            print(e.response)
            return {}
        
    def list_users(self):

        try:
            return self._list_all("list_users")
        except self._client.exceptions.InternalErrorException as e:
            print(e.response)
            return {}
        
    def update_user_attributes(self, username, new_attrs):

        self._client.admin_update_user_attributes(
            UserPoolId=self._settings.userpool_id,
            Username=username,
            UserAttributes=new_attrs
        )

    def get_user_from_sub(self, user_sub):

        response = self.list_users()
        cognito_users = response.get("Users", None)

        if cognito_users is None:
            raise HTTPException(status_code=403, detail="No users")
        
        matching_user = next((
                _user for _user in cognito_users
                if any(attr["Name"] == "sub" and attr["Value"] == user_sub for attr in _user["Attributes"])
            ), None)
        
        return matching_user
    
def verify_api_key(
        _api_key: str = Depends(header_scheme),
        db_session: Session = Depends(get_db),
):
    
    env_settings = CognitoSettings()
    env_key = env_settings.lambda_api_key

    if _api_key != env_key:
        raise HTTPException(status_code=403, detail="Incorrect access code.")
    
    return db_session

# Function to Verify JWT Token
def verify_token(
        token: str = Security(security), 
        db_session: Session = Depends(get_db),
    ):

    cognito_client = CognitoClient()
    try:
        headers = jwt.get_unverified_header(token.credentials)
        key = cognito_client.public_keys.get(headers["kid"])

        if not key:
            raise HTTPException(status_code=401, detail="Invalid token")

        decoded_token = jwt.decode(
            token.credentials,
            RSAAlgorithm.from_jwk(json.dumps(key)),
            **cognito_client.token_settings,
        )

        email = decoded_token.get("email")
        sub = decoded_token.get("sub")

        # Check if the user is disabled
        response = cognito_client.admin_get_user(email)
        if response["Enabled"] == False:
            raise HTTPException(status_code=403, detail="User is disabled")

        user_attr = response.get("UserAttributes", [])
        user_email = next((_attr["Value"] for _attr in user_attr if _attr["Name"] == "email"), None)
        user_name = next((_attr["Value"] for _attr in user_attr if _attr["Name"] == "name"), None)

        user_groups_response = cognito_client.admin_list_groups_for_user(email)
        groups = user_groups_response.get("Groups", [])
        all_group_names = {group["GroupName"] for group in groups}
        if REMOVED_GROUP in all_group_names or not all_group_names & cognito_client.allowed_groups:
            raise HTTPException(status_code=403, detail="Not authorised.")

        is_admin = False
        user_group_names = []
        for group in groups:
            if group["GroupName"] == "glad_admin":
                is_admin = True
            else:
                user_group_names.append(group["GroupName"])

        username = response.get("Username", "")
        return CognitoUser(
            sub, user_email, user_name, is_admin, user_group_names, db_session, cognito_client,
            username=username, is_shop_account=username.lower() in cognito_client.shop_usernames,
        )

    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")
