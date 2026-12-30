#!/usr/bin/env bash
# exit on error
set -o errexit

pip install -r requirements.txt

# The Hindi and Marathi text (the compiled .mo files are not in the repository). It needs gettext's msgfmt: a machine
# without it still deploys, in English, and says so here.
if command -v msgfmt > /dev/null; then
  python manage.py compilemessages -l hi -l mr
else
  echo "WARNING: msgfmt (gettext) is not installed: Hindi and Marathi pages will show English text." >&2
fi

python manage.py collectstatic --no-input
python manage.py migrate
