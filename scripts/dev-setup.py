"""Generate local-only secrets without replacing existing configuration."""
from pathlib import Path
import secrets
from cryptography.fernet import Fernet
p=Path('.env')
if p.exists(): raise SystemExit('.env already exists; left unchanged')
password=secrets.token_urlsafe(32)
token=secrets.token_urlsafe(32)
s=Path('.env.example').read_text().replace('replace-with-a-long-random-password',password).replace('replace-with-a-long-random-secret',secrets.token_urlsafe(32)).replace('generate-a-fernet-key',Fernet.generate_key().decode())
s=s.replace('ALLOW_DEMO_AUTH=false','ALLOW_DEMO_AUTH=true').replace('DEMO_TOKEN=\n',f'DEMO_TOKEN={token}\n')
p.write_text(s);p.chmod(0o600)
print('Created local demo configuration. Never deploy this demo configuration publicly.')
