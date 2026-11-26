import json
from time import time
from sqlalchemy import func, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert

from migrations.v001_workbench import upgrade
from src.config.resources import engine
from src.config.settings import DEMO_PASSWORD
from src.constants.job_state import JobState
from src.constants.roles import Role
from src.domain.scenario import CONFIG, FIXTURES, run
from src.models.cases import cases
from src.models.runs import runs
from src.models.users import users
from src.utils.passwords import hash_password
from src.utils.serial import content_digest


def insert_new(db, table, key, values):
    if db.dialect.name == "postgresql":
        stmt = pg_insert(table).values(**values).on_conflict_do_nothing(index_elements=[key])
    else:
        stmt = mysql_insert(table).values(**values).on_duplicate_key_update(**{key: table.c[key]})
    db.execute(stmt)


def setup_schema():
    with engine.begin() as db:
        upgrade(db)


def seed():
    with engine.begin() as db:
        existing = set(db.execute(select(users.c.username)).scalars())
        for role in Role:
            if role.value not in existing:
                insert_new(db, users, "username", {
                    "username": role.value, "role": role.value, "password_hash": hash_password(DEMO_PASSWORD),
                })
        for fixture in FIXTURES:
            insert_new(db, cases, "code", {**fixture, "created_by": "seed"})
            # 演示口径随任务演进；已存在的同名演示资料同步到当前 JSON。
            db.execute(update(cases).where(cases.c.code == fixture["code"]).values(**fixture))

        # 让交接页面在首次启动时就有一份完整的 K7 站端状态，不必先手动跑批。
        main_fixture = FIXTURES[0]
        case_id = db.scalar(select(cases.c.id).where(cases.c.code == main_fixture["code"]))
        result = run(main_fixture["payload"], CONFIG["default_parameter"], None)
        digest = content_digest(result)
        has_current_run = db.scalar(
            select(runs.c.id).where(runs.c.case_id == case_id, runs.c.digest == digest).limit(1)
        )
        if case_id is not None and has_current_run is None:
            now = int(time())
            db.execute(runs.insert().values(
                case_id=case_id,
                status=JobState.DONE,
                parameter=CONFIG["default_parameter"],
                actor="seed",
                created_at=now,
                finished_at=now,
                result=result,
                failure=None,
                digest=digest,
            ))
        return {table.name: db.scalar(select(func.count()).select_from(table)) for table in (users, cases, runs)}


if __name__ == "__main__":
    setup_schema()
    print(json.dumps(seed(), sort_keys=True))
