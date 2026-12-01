FROM python:3.13-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl git unixodbc \
    && curl -fsSL -o /tmp/microsoft-prod.deb https://packages.microsoft.com/config/debian/12/packages-microsoft-prod.deb \
    && dpkg -i /tmp/microsoft-prod.deb \
    && apt-get update \
    && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 \
    && rm -rf /var/lib/apt/lists/* /tmp/microsoft-prod.deb

WORKDIR /app
COPY requirements-dbt.txt .
RUN python -m venv .venv-dbt \
    && .venv-dbt/bin/python -m pip install --no-cache-dir -r requirements-dbt.txt
ENV PATH="/app/.venv-dbt/bin:${PATH}" PYTHONDONTWRITEBYTECODE=1
COPY run_pipeline.py .
COPY dbt/dbt_project.yml dbt/profiles.yml ./dbt/
COPY dbt/models/ ./dbt/models/
COPY dbt/macros/ ./dbt/macros/
COPY dbt/tests/ ./dbt/tests/
COPY docker/run_fixture.py docker/fixture.sql ./docker/
CMD ["python", "docker/run_fixture.py"]
