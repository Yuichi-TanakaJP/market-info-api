# Keep the Python base image reproducible. Refresh this digest intentionally
# together with the dependency lock files.
FROM python:3.14.11-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76

WORKDIR /app

# Verify the bundled library used by Python rather than assuming the base tag.
RUN python -c "import sys, pyexpat; assert sys.version_info[:3] == (3, 14, 11); assert pyexpat.EXPAT_VERSION == 'expat_2.11.0'"

# The pinned base already supplies the security-updated pip and CPython TLS trust.
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock

COPY app/ ./app/
RUN python -m compileall -q /app/app

ARG APP_SOURCE_COMMIT
ENV APP_SOURCE_COMMIT=$APP_SOURCE_COMMIT

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
