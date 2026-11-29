"""Kirana Voice Khata backend package.

Logical module organization:
- Configuration: `config`
- Error handling: `errors`
- Database configuration, schema DDL & migrations: `database`
- Pydantic schemas: `models`
- Intent taxonomy & registry: `intents`
- Business services: `ledger`, `orders`, `reminders`, `pipeline`, `resolver`, `money`, `numbers`
- External service adapters: `stt`, `tts`, `extractor`, `audio`
- API routes & FastAPI entrypoint: `routes`, `main`
"""
