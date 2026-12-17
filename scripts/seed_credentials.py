"""Seed the 6 required identities (2 feeds + 4 readers) with generated tokens.

Usage:
    python -m scripts.seed_credentials
    python -m scripts.seed_credentials --write-env .env
"""

import argparse
from pathlib import Path
import secrets

import psycopg

from app.auth import hash_token
from app.db import get_database_url

IDENTITIES = [
    ("ALDER_FEED_TOKEN", "alder_feed", "alder", "feed"),
    ("BIRCH_FEED_TOKEN", "birch_feed", "birch", "feed"),
    ("ALDER_OPS_TOKEN", "alder_ops", "alder", "operations"),
    ("ALDER_FINANCE_TOKEN", "alder_finance", "alder", "finance"),
    ("BIRCH_OPS_TOKEN", "birch_ops", "birch", "operations"),
    ("BIRCH_FINANCE_TOKEN", "birch_finance", "birch", "finance"),
]


def seed_identities() -> dict[str, str]:
    """Generate fresh random tokens and upsert their SHA-256 hashes into PostgreSQL."""
    generated: dict[str, str] = {}

    with psycopg.connect(get_database_url()) as conn:
        with conn.transaction():
            for env_var, label, company_id, role in IDENTITIES:
                raw_token = f"synq_{label}_{secrets.token_urlsafe(24)}"
                conn.execute(
                    """
                    INSERT INTO api_credentials (token_hash, label, company_id, role)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (label) DO UPDATE
                    SET token_hash = EXCLUDED.token_hash,
                        company_id = EXCLUDED.company_id,
                        role = EXCLUDED.role
                    """,
                    (hash_token(raw_token), label, company_id, role),
                )
                generated[env_var] = raw_token

    return generated


def update_env_file(env_path: Path, tokens: dict[str, str]) -> None:
    """Write or update token entries in a local .env file without removing DB settings."""
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()
    elif Path(".env.example").exists():
        lines = Path(".env.example").read_text(encoding="utf-8").splitlines()
    else:
        lines = []

    remaining = dict(tokens)
    updated_lines: list[str] = []

    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            key, _ = line.split("=", 1)
            key = key.strip()
            if key in remaining:
                updated_lines.append(f"{key}={remaining.pop(key)}")
                continue
        updated_lines.append(line)

    for key, value in remaining.items():
        updated_lines.append(f"{key}={value}")

    env_path.write_text("\n".join(updated_lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed demo feed and reader credentials.")
    parser.add_argument("--write-env", type=Path, default=Path(".env"))
    args = parser.parse_args()

    tokens = seed_identities()
    update_env_file(args.write_env, tokens)
    print(f"Seeded {len(tokens)} identities into database and saved tokens to {args.write_env}.")
    print("Keep .env out of version control and logs.")


if __name__ == "__main__":
    main()
