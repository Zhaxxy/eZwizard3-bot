import asyncio
import random
import uuid
import urllib.parse
import datetime
from typing import Any, NamedTuple, cast

import httpx

# https://github.com/isFakeAccount/psnawp/tree/f0210d36c514d05b58c30f4d4e3a04f8460051fe
# uses borrowed code from this
# keep note of this
# TODO will self rate limit at 300 requests per 15 minutes. However, it is still important that you don't send bulk requests using this API. Excessive use of API may lead to your PSN account being temporarily or permanently banned.
class PS4AccountID:
    __slots__ = ('_account_id',)
    def __init__(self, account_id: str) -> None:
        account_id = account_id.split(' ')[0]
        if len(account_id) != 16:
            raise ValueError('Invalid account id, length is not 16')
        int(account_id,16)
        account_id = account_id.lower()
        
        # TODO make this be a bool option in the init function, make it default always check this but have it False in places where it needs to be (eg when mounting the save first time to check param.sfo)
        # if account_id[0] in 'abcdef':
            # raise ValueError('Invalid account id, does not start with a number')
        self._account_id = account_id.lower()
    
    def __repr__(self) -> str:
        return f'{type(self).__name__}({self.account_id!r})'
    
    def __bytes__(self) -> bytes:
        return bytes.fromhex(self.account_id)[::-1]

    def __hash__(self) -> int:
        return hash(self.account_id)

    def __eq__(self, value: object) -> bool:
        if not isinstance(value,PS4AccountID):
            return NotImplemented
        return self.account_id == value.account_id
    
    def __bool__(self) -> bool:
        return self.account_id != '0000000000000000'

    @property
    def to_2_uints32(self) -> tuple[bytes,bytes]:
        return bytes.fromhex(self.account_id[8:16])[::-1],bytes.fromhex(self.account_id[:8])[::-1]
    
    @property
    def to_dec_int_str(self) -> str:
        return str(int(self.account_id,16))
    
    @property
    def account_id(self) -> str:
        return self._account_id

    @classmethod
    def from_bytes(cls,account_id_bytes: bytes) -> 'PS4AccountID':
        return cls(account_id_bytes[::-1].hex())

    @classmethod
    def from_account_id_number(cls, account_id_int: str | int) -> 'PS4AccountID':
        return cls(f'{int(account_id_int):016x}')


class PsnUser(NamedTuple):
    account_id: PS4AccountID
    username: str


class PsnUserNotFound(Exception):
    pass


class PsnTokenExpired(Exception):
    pass


class PsnLoginError(Exception):
    pass


_AUTH_METADATA: dict[str, str] = {
    "CLIENT_ID": "09515159-7237-4370-9b40-3806e67c0891",
    "SCOPE": "psn:mobile.v2.core psn:clientapp",
    "REDIRECT_URI": "com.scee.psxandroid.scecompcall://redirect",
}
_AUTH_HEADER: dict[str, str] = {
    "Authorization": "Basic MDk1MTUxNTktNzIzNy00MzcwLTliNDAtMzgwNmU2N2MwODkxOnVjUGprYTV0bnRCMktxc1A=",
}
class PsnApiAccountIdGetter:
    __slots__ = ('_npsso_cookie','_cid','_user_agent','_access_token','_access_token_expiry','_refresh_token','_refresh_token_expiry')
    def __init__(self,/,npsso_cookie: str) -> None:
        self._npsso_cookie = npsso_cookie
        self._cid = str(uuid.UUID(int=uuid.getnode()))
        # https://github.com/isFakeAccount/psnawp/blob/f0210d36c514d05b58c30f4d4e3a04f8460051fe/src/psnawp_api/psnawp.py#L64-L76
        self._user_agent = random.choice((
            "Mozilla/5.0 (Linux; Android 6.0; Nexus 5 Build/MRA58N) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/55.0.6598.1817 Mobile Safari/537.36",
            "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Mobile Safari/537.36",
            "Mozilla/5.0 (Linux; Android 5.0; SM-G900P Build/LRX21T) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/39.0.5707.1741 Mobile Safari/537.36",
            "Mozilla/5.0 (Android 14; Mobile; rv:137.0) Gecko/137.0 Firefox/137.0",
            "Mozilla/5.0 (Linux; Android 6.0; Nexus 5 Build/MRA58N) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/55.0.9318.1385 Mobile Safari/537.36"
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_3_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/135.0.7049.83 Mobile/15E148 Safari/604.1",
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1",
            "Mozilla/5.0 (iPhone; CPU iPhone OS 11_0 like Mac OS X) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/44.0.2469.1901 Mobile Safari/537.36",
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_3_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.3.1 Mobile/15E148 Safari/604.1",
            "Mozilla/5.0 (iPhone; CPU iPhone OS 18_3_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.3.1 Mobile/15E148 Safari/604.1",
        ))
        self._access_token: str | None = None
        self._access_token_expiry: datetime.datetime | None = None
        self._refresh_token: str | None = None
        self._refresh_token_expiry: datetime.datetime | None = None

    
    async def _base_fetch_access_and_refresh_token(self,login_headers: dict[str,str],data: dict[str,str]) -> None:
        login_url = 'https://ca.account.sony.com/api/authz/v3/oauth/token'
        async with httpx.AsyncClient() as client:
            response = await client.post(login_url,headers=login_headers,data=data)
            response.raise_for_status()
            data = response.json()
            self._access_token_expiry = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=int(data["expires_in"]) - 30)
            self._refresh_token_expiry = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=int(data["refresh_token_expires_in"]) - 30)
            scope = tuple(sorted(data['scope'].split(' ')))
            if scope != ('psn:clientapp','psn:mobile.v2.core'):
                raise Exception(f"{scope = }, should be psn:mobile.v2.core psn:clientapp")
            
            if data['token_type'] != 'bearer':
                raise Exception(f"{data['token_type'] = }, should be bearer")
            
            self._access_token = data['access_token']
            self._refresh_token = data['refresh_token']


    async def _fetch_new_access_token_from_refresh_token(self) -> None:
        if not (self._refresh_token and self._refresh_token_expiry):
            raise RuntimeError(f'there is no self._refresh_token, run `do_auth` first')
        if datetime.datetime.now(datetime.timezone.utc) >= self._refresh_token_expiry:
            raise PsnTokenExpired('refresh token expired, run `do_auth` again')
        login_headers = _AUTH_HEADER | {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "com.sony.snei.np.android.sso.share.oauth.versa.USER_AGENT",
        }
        data = {
            "refresh_token": self._refresh_token,
            "grant_type": "refresh_token",
            "scope": _AUTH_METADATA["SCOPE"],
            "token_format": "jwt",
        }
        await self._base_fetch_access_and_refresh_token(login_headers,data)

    async def _fetch_new_refresh_and_access_token(self, auth_code: str) -> None:
        # https://github.com/isFakeAccount/psnawp/blob/f0210d36c514d05b58c30f4d4e3a04f8460051fe/src/psnawp_api/core/authenticator.py#L208-L220
        login_headers = _AUTH_HEADER | {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "com.sony.snei.np.android.sso.share.oauth.versa.USER_AGENT",
            "X-Psn-Correlation-Id": self._cid,
        }
        data = {
            "cid": self._cid,
            "code": auth_code,
            "grant_type": "authorization_code",
            "redirect_uri": _AUTH_METADATA["REDIRECT_URI"],
            "scope": _AUTH_METADATA["SCOPE"],
            "token_format": "jwt",
        }
        await self._base_fetch_access_and_refresh_token(login_headers,data)


    async def get_auth_code(self) -> str:
        # https://github.com/isFakeAccount/psnawp/blob/f0210d36c514d05b58c30f4d4e3a04f8460051fe/src/psnawp_api/core/authenticator.py#L239
        login_headers = {
            "User-Agent": self._user_agent,
            "Cookie": f"npsso={self._npsso_cookie}",
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Requested-With": "com.scee.psxandroid",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "same-site",
            "Sec-Fetch-User": "?1",
        }
        login_url_params = {
            "access_type": "offline",
            "cid": self._cid,
            "client_id": _AUTH_METADATA["CLIENT_ID"],
            "device_base_font_size": "10",
            "device_profile": "mobile",
            "elements_visibility": "no_aclink",
            "enable_scheme_error_code": "true",
            "no_captcha": "true",
            "PlatformPrivacyWs1": "minimal",
            "redirect_uri": _AUTH_METADATA["REDIRECT_URI"],
            "response_type": "code",
            "scope": _AUTH_METADATA["SCOPE"],
            "service_entity": "urn:service-entity:psn",
            "service_logo": "ps",
            "smcid": "psapp:signin",
            "support_scheme": "sneiprls",
            "turnOnTrustedBrowser": "true",
            "ui": "pr",
        }
        login_url = 'https://ca.account.sony.com/api/authz/v3/oauth/authorize'
        async with httpx.AsyncClient() as client:
            response = await client.get(login_url,headers=login_headers,params=login_url_params,follow_redirects=False)
            if response.status_code != 302:
                raise PsnLoginError(f'{login_url} returned {response.status_code}, should be 302')

            location = response.headers.get('Location','')
            if not location:
                raise PsnLoginError(f'no Location header in the {login_url} response')
            
            try:
                code_and_cid_dict = urllib.parse.parse_qs(urllib.parse.urlparse(location).query)
            except Exception:
                raise PsnLoginError(f'Failed to parse Location header from {login_url}') from None
            
            try:
                code_and_cid_dict['code']
            except KeyError:
                raise PsnLoginError(f'no "code" was in Location header from {login_url} (likley expired or invalid npsso_cookie)') from None
            
            try:
                v3_code, = code_and_cid_dict['code']
            except Exception:
                raise PsnLoginError(f'too many "code"s in Location header from {login_url}') from None
            
            if not isinstance(v3_code,str):
                raise PsnLoginError(f'{type(v3_code) = } {login_url = }') from None
            
            if not v3_code.startswith('v3'):
                raise PsnLoginError(f'invalid "code" in Location header from {login_url} (does not start with v3)')

            try:
                code_and_cid_dict['cid']
            except KeyError:
                raise PsnLoginError(f'no "cid" was in Location header from {login_url}') from None
            
            try:
                cid, = code_and_cid_dict['cid']
            except Exception:
                raise PsnLoginError(f'too many "cid"s in Location header from {login_url}') from None
            
            if not cid == self._cid:
                raise PsnLoginError(f'"cid" in Location header from {login_url} was not the same as self._cid')
            
            
            if response.headers.get('X-Psn-Correlation-Id','') != self._cid:
                raise PsnLoginError(f'X-Psn-Correlation-Id either does not exist or is not the same as self._cid')
            return v3_code
    
    async def _get_v1_response(self,account_id_int_str: str) -> dict[str,Any]:
        if not self._access_token:
            await self.do_auth()
        await self.fetch_new_tokens_if_needed()
        headers = {
            'User-Agent':self._user_agent,
            'Accept-Encoding':'gzip, deflate',
            'Accept':'*/*',
            'Connection':'keep-alive',
            'Accept-Language':'en-US,en;q=0.9',
            'Country':'US',
            'Authorization':f'Bearer {self._access_token}'
        }
        url = f'https://m.np.playstation.com/api/userProfile/v1/internal/users/{account_id_int_str}/profiles'
        async with httpx.AsyncClient() as client:
            response = await client.get(url,headers=headers)
            if response.status_code == 404:
                raise PsnUserNotFound(f'{account_id_int_str = } not found')
            response.raise_for_status()
            return cast(dict[str, Any], response.json())


    async def _get_legacy_response(self,psn_username: str) -> dict[str,Any]:
        if not self._access_token:
            await self.do_auth()
        await self.fetch_new_tokens_if_needed()
        headers = {
            'User-Agent':self._user_agent,
            'Accept-Encoding':'gzip, deflate',
            'Accept':'*/*',
            'Connection':'keep-alive',
            'Accept-Language':'en-US,en;q=0.9',
            'Country':'US',
            'Authorization':f'Bearer {self._access_token}'
        }
        url = f'https://us-prof.np.community.playstation.net/userProfile/v1/users/{psn_username}/profile2?fields=accountId%2ConlineId%2CcurrentOnlineId'
        async with httpx.AsyncClient() as client:
            response = await client.get(url,headers=headers)
            if response.status_code == 404:
                raise PsnUserNotFound(f'{psn_username} not found')
            response.raise_for_status()
            return cast(dict[str, Any], response.json())
    
    
    async def fetch_new_tokens_if_needed(self) -> None:
        if not (
            self._access_token_expiry and
            self._access_token and
            self._refresh_token_expiry and
            self._refresh_token
        ):
            raise RuntimeError(f'there is no self._refresh_token, run `do_auth` first') 
        if datetime.datetime.now(datetime.timezone.utc) < self._access_token_expiry: 
            return
        if datetime.datetime.now(datetime.timezone.utc) < self._refresh_token_expiry:
            await self._fetch_new_access_token_from_refresh_token()
        else:
            await self.do_auth()

    async def do_auth(self) -> None:
        await self._fetch_new_refresh_and_access_token(await self.get_auth_code())

    async def change_npsso_cookie(self,/,npsso_cookie: str) -> None:
        self._npsso_cookie = npsso_cookie
        await self.do_auth()
    
    async def get_user_from_account_id(self,/,account_id_hex: PS4AccountID | str) -> PsnUser:
        if isinstance(account_id_hex,str):
            account_id_hex = PS4AccountID(account_id_hex)
        data = await self._get_v1_response(account_id_hex.to_dec_int_str)
        return PsnUser(account_id_hex,data['onlineId'])

    async def get_user_from_username(self,/,psn_username: str) -> PsnUser:
        data = await self._get_legacy_response(psn_username)
        return PsnUser(PS4AccountID.from_account_id_number(data['profile']['accountId']),data['profile']['onlineId'])


