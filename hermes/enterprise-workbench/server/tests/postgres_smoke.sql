-- Run only in a disposable, empty PostgreSQL database. No external credentials.
\set ON_ERROR_STOP on
BEGIN;
CREATE SCHEMA workbench_smoke;
SET LOCAL search_path = workbench_smoke;
\i /tmp/workbench-schema.sql
INSERT INTO realm VALUES (1, 'fixture-app', 'fixture-corp');
INSERT INTO employee VALUES ('00000000-0000-4000-8000-000000000001', 'enrolled', '张三');
INSERT INTO assigned_skill SELECT workspace_id, 'support', '整份文本' FROM employee;
INSERT INTO login_flow VALUES ('state', 'browser', 'challenge', 49555, 'client-state', 300);
DO $$
DECLARE ws text; doc text;
BEGIN
    DELETE FROM login_flow WHERE digest='state' AND browser='wrong' AND expires>0;
    IF FOUND THEN RAISE EXCEPTION 'browser not checked'; END IF;
    DELETE FROM login_flow WHERE digest='state' AND browser='browser' AND expires>0;
    IF NOT FOUND THEN RAISE EXCEPTION 'flow was not consumed'; END IF;
    INSERT INTO login_grant SELECT 'grant',workspace_id,'challenge',60 FROM employee WHERE union_id='unknown';
    IF FOUND THEN RAISE EXCEPTION 'unenrolled grant'; END IF;
    INSERT INTO login_grant SELECT 'grant',workspace_id,'challenge',60 FROM employee WHERE union_id='enrolled';
    DELETE FROM login_grant WHERE digest='grant' AND challenge='challenge' AND expires>0 RETURNING workspace_id INTO STRICT ws;
    INSERT INTO desktop_session VALUES ('session', ws, 28800);
    DELETE FROM login_grant WHERE digest='grant' AND challenge='challenge' AND expires>0;
    IF FOUND THEN RAISE EXCEPTION 'grant replay'; END IF;
    SELECT a.content INTO STRICT doc FROM desktop_session s JOIN employee e USING (workspace_id)
        LEFT JOIN assigned_skill a USING (workspace_id) WHERE s.digest='session' AND s.expires>0;
    IF doc <> '整份文本' THEN RAISE EXCEPTION 'wrong skill'; END IF;
    DELETE FROM employee WHERE union_id='enrolled';
    IF EXISTS (SELECT FROM desktop_session) OR EXISTS (SELECT FROM assigned_skill) THEN RAISE EXCEPTION 'offboarding failed'; END IF;
END $$;
ROLLBACK;
