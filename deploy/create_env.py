"""Create private server configuration without embedding credentials in source."""
import argparse
import os
from pathlib import Path
import re
import secrets

parser=argparse.ArgumentParser()
parser.add_argument('--domain',required=True,help='radio.example.com')
args=parser.parse_args()
domain=args.domain.encode('idna').decode('ascii').lower()
if len(domain)>253 or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',domain):
    parser.error('请输入完整域名，不含 https://、端口或路径')
path=Path(__file__).resolve().parents[1]/'.env'
gateway,control=secrets.token_urlsafe(24),secrets.token_urlsafe(24)
fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
with os.fdopen(fd,'w',encoding='utf-8',newline='\n') as f:
    f.write(f'RADIO_DOMAIN={domain}\nGATEWAY_TOKEN={gateway}\nCONTROL_TOKEN={control}\nTX_ENABLED=false\n')
print(f'Created {path}\nAndroid URL: wss://{domain}/gateway\nGATEWAY_TOKEN: {gateway}\nCONTROL_TOKEN: {control}\nBoth tokens allow 6-32 characters and may be identical.\nTransmit is disabled for the initial receive test.')
