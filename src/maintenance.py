import re
import unicodedata

from flask import g
from sqlalchemy import UniqueConstraint, inspect, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.schema import CreateColumn

from language import tr
from poste import Problem
from store import Control, models, Session, engine, log, save


def _simple_column(column):
    return (column.nullable and not column.primary_key and not column.foreign_keys
            and not column.unique and not column.constraints and column.server_default is None
            and column.identity is None and column.computed is None
            and not any(column.name in c.columns for c in column.table.constraints))


def _inspect(conn):
    inspector = inspect(conn)
    tables = set(inspector.get_table_names())
    views = set(inspector.get_view_names())
    actions, issues = {}, []
    if conn.dialect.name == 'sqlite' and conn.exec_driver_sql('PRAGMA quick_check(1)').scalar() != 'ok':
        return {}, [['integrity', 'SQLite']]
    for table in Control.metadata.sorted_tables + models().Base.metadata.sorted_tables:
        name = table.name
        if name not in tables:
            if name in views:
                issues.append(['view', name])
            else:
                actions['table', name] = table
            continue
        columns = {c['name']: c for c in inspector.get_columns(name)}
        pk = inspector.get_pk_constraint(name)['constrained_columns']
        if pk != list(table.primary_key.columns.keys()):
            issues.append(['primary', name])
        for col in table.columns:
            key = f'{name}.{col.name}'
            if col.name not in columns:
                if _simple_column(col):
                    actions['column', key] = col
                else:
                    issues.append(['required', key])
            else:
                actual = columns[col.name]
                if actual['nullable'] != col.nullable:
                    issues.append(['nullable', key])
                expected_type = col.type.compile(dialect=conn.dialect).upper()
                actual_type = actual['type'].compile(dialect=conn.dialect).upper()
                if conn.dialect.name == 'mysql':
                    actual_type = re.sub(r'^(INTEGER|BIGINT)\(\d+\)', r'\1', actual_type)
                if expected_type != actual_type:
                    issues.append(['type', key])
        present = [c for c in table.columns if c.name in columns]
        if present:
            conn.execute(select(*present).limit(0)).close()
        if table.foreign_key_constraints:
            refs = inspector.get_foreign_keys(name)
            for fk in table.foreign_key_constraints:
                if not any(ref['constrained_columns'] == list(fk.column_keys)
                           and ref['referred_table'] == fk.referred_table.name
                           and ref['referred_columns'] == [e.column.name for e in fk.elements] for ref in refs):
                    issues.append(['foreign', name + '.' + ','.join(fk.column_keys)])
        indexes = {idx['name']: idx for idx in inspector.get_indexes(name)}
        for idx in sorted(table.indexes, key=lambda i: i.name):
            key = f'{name}.{idx.name}'
            expected = list(idx.columns.keys())
            actual = indexes.get(idx.name)
            if actual:
                if (actual['column_names'] != expected or bool(actual['unique']) != bool(idx.unique)
                        or actual.get('dialect_options', {}).get('sqlite_where') is not None):
                    issues.append(['conflict', key])
            elif idx.unique:
                issues.append(['unique', key])
            elif all(c in columns or ('column', f'{name}.{c}') in actions for c in expected):
                actions['index', key] = idx
            else:
                issues.append(['dependency', key])
        unique = [c for c in table.constraints if isinstance(c, UniqueConstraint)]
        if unique:
            existing = [c['column_names'] for c in inspector.get_unique_constraints(name)]
            for constraint in unique:
                if list(constraint.columns.keys()) not in existing:
                    issues.append(['unique', name + '.' + ','.join(constraint.columns.keys())])
    return actions, issues


def _report():
    with engine.connect() as conn:
        conn.execute(select(1)).scalar_one()
        actions, issues = _inspect(conn)
    return dict(database=engine.dialect.name, tables=len(Control.metadata.tables) + len(models().Base.metadata.tables), plan=list(actions), manual=issues), actions


def _apply(actions):
    for (kind, _), obj in actions.items():
        with engine.begin() as conn:
            if kind == 'column':
                table = conn.dialect.identifier_preparer.format_table(obj.table)
                definition = CreateColumn(obj).compile(dialect=conn.dialect)
                conn.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN {definition}')
            else:
                obj.create(conn, checkfirst=True)


def _audit(action, target):
    with Session.begin() as db:
        log(db, g.ip, action, target)


def register(app, fresh, lock):
    @app.post('/api/page-title')
    def page_title():
        fresh()
        title = g.body.get('title')
        if (not isinstance(title, str) or len(title) > 100
                or any(unicodedata.category(c) in ('Cc', 'Cs', 'Zl', 'Zp') for c in title)):
            raise Problem(tr('请填写最多 100 个字符的单行标题。', 'Enter a single-line title of up to 100 characters.'))
        title = title.strip()
        with lock, Session.begin() as db:
            save(db, 'page_title', title)
            log(db, g.ip, '更新网页标题 / Updated page title', title)
        return dict(title=title)

    @app.post('/api/database')
    def database():
        action = g.body.get('action')
        if action not in ('check', 'repair'):
            raise Problem(tr('请选择检查或修复。', 'Choose check or repair.'))
        repair = action == 'repair'
        if repair:
            fresh()
        with lock:
            try:
                report, actions = _report()
                missing_audit = ('table', models().Event.__tablename__) in actions
                if repair:
                    if g.body.get('confirm') is not True or g.body.get('plan') != [list(k) for k in actions]:
                        raise Problem(tr('请重新检查数据库并确认最新方案。', 'Check the database again and confirm the current plan.'), 409)
                    if actions:
                        if missing_audit:
                            app.logger.warning('Restoring audit table, ip=%s', g.ip)
                            _apply({('table', models().Event.__tablename__): actions.pop(('table', models().Event.__tablename__))})
                        _audit('开始数据库修复 / Started database repair', ', '.join(key for _, key in report['plan']))
                        _apply(actions)
                        report, _ = _report()
                event = '数据库修复复查 / Rechecked database' if repair else '检查数据库 / Checked database'
                try:
                    _audit(event, f"{report['database']} · pending={len(report['plan'])} · manual={len(report['manual'])}")
                except SQLAlchemyError:
                    app.logger.warning('Database %s: audit unavailable, ip=%s', action, g.ip)
                    if not missing_audit or repair:
                        report['manual'].append(['audit', models().Event.__tablename__])
                        report['blocked'] = True
                return report
            except SQLAlchemyError as exc:
                app.logger.error('Database %s failed: %s, ip=%s', action, type(exc).__name__, g.ip)
                try:
                    _audit('数据库维护失败 / Database maintenance failed', action)
                except SQLAlchemyError:
                    app.logger.error('Database audit unavailable')
                raise Problem(tr('数据库检查、审计或修复失败。请核对连接、权限和表结构；部分增量可能已生效，请重新检查。',
                                 'Database check, audit or repair failed. Review connectivity, permissions and schema. Some changes may have applied; check again.'), 503) from exc
