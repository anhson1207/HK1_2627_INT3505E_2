#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -e .env ]; then
  echo '.env already exists; keeping it unchanged.'
  exit 0
fi
umask 077
python3 - <<'PY'
import secrets
from pathlib import Path
p = Path('.env')
p.write_text(''.join([
    f'FLASK_SECRET_KEY={secrets.token_hex(32)}\n',
    f'JWT_SECRET_KEY={secrets.token_hex(32)}\n',
    'JWT_ISSUER=soa-social-api\n',
    'JWT_AUDIENCE=soa-social-client\n',
    'DATABASE_PATH=data/social.db\n',
    'RATELIMIT_STORAGE_URI=memory://\n',
    'FORCE_HTTPS=false\n',
    'DEMO_USER_EMAIL=an@example.com\n',
    f'DEMO_USER_PASSWORD={secrets.token_urlsafe(18)}\n',
    'DEMO_SECOND_EMAIL=binh@example.com\n',
    f'DEMO_SECOND_PASSWORD={secrets.token_urlsafe(18)}\n',
]), encoding='utf-8')
p.chmod(0o600)
print('Created .env with random secrets and demo account passwords (not committed).')
PY
