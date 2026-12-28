#!/bin/sh

# Exit immediately if a command exits with a non-zero status
set -e

# Compile translation messages (first: a migration can write a notice in the person's own language)
echo "Compiling translation messages..."
python manage.py compilemessages

# Apply database migrations
echo "Applying database migrations..."
python manage.py migrate

# Collect static files
echo "Collecting static files..."
python manage.py collectstatic --noinput

# Execute the passed command (e.g., runserver)
echo "Starting application..."
exec "$@"
