BEGIN;

-- Use the existing issuer membership and holder scopes. A financing route
-- alone grants nobody a current copy of the entire Cap Table.
CREATE FUNCTION webos_cap_table.capture_retired_issuers() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF NOT EXISTS(SELECT FROM webos_ledger.retired r WHERE r.subject=NEW.subject)
        OR NOT webos_teams.available_to(NEW.subject)
        OR NOT webos_files.app_available_to('cap-table',NEW.subject) THEN
        RETURN NULL;
    END IF;
    PERFORM pg_advisory_xact_lock(4831,0);
    PERFORM FROM webos_files.home h JOIN webos_files.home_permission hp USING(subject)
    WHERE h.subject=NEW.subject AND h.enabled AND h.state='ready' AND hp.operation='read' AND hp.allowed
    FOR SHARE OF h,hp;
    IF NOT FOUND THEN RETURN NULL; END IF;

    INSERT INTO webos_teams.retired_project(business,project,revision,title,catalog)
    SELECT p.business,p.project,webos_exchange.reference(p.owner_subject,p.item,e.ordinal),e.title,e.catalog
    FROM webos_teams.project p
    JOIN webos_teams.member m ON (m.business,m.subject,m.role)=(p.business,p.owner_subject,'manager')
    JOIN LATERAL (
        SELECT a.title,a.ordinal,true AS catalog FROM webos_files.current_app_project a
        WHERE (a.subject,a.id,a.codec)=(p.owner_subject,p.item,'cap-table/1-json-1')
        UNION ALL
        SELECT f.name,f.ordinal,false FROM webos_files.current_entry f
        WHERE (f.subject,f.id)=(p.owner_subject,p.item) AND NOT f.directory AND f.ordinal IS NOT NULL
    ) e ON true
    JOIN webos_cap_table.edition native ON (native.subject,native.item,native.ordinal)=(p.owner_subject,p.item,e.ordinal)
    WHERE p.owner_subject=NEW.subject AND p.kind='cap-table' AND EXISTS(
        SELECT FROM webos_cap_table.viewer_scope s JOIN webos_teams.member viewer
          ON (viewer.business,viewer.subject)=(s.business,s.viewer)
        WHERE (s.business,s.project)=(p.business,p.project) AND s.viewer<>NEW.subject
          AND webos_teams.available_to(s.viewer) AND webos_files.app_available_to('cap-table',s.viewer)
    )
    ORDER BY p.business,p.project
    ON CONFLICT (business,project) DO NOTHING;
    RETURN NULL;
END;
$$;
CREATE TRIGGER capture_retired_cap_table_issuers AFTER INSERT ON webos_management.am_retiring
FOR EACH ROW EXECUTE FUNCTION webos_cap_table.capture_retired_issuers();

CREATE FUNCTION webos_cap_table.release_unused_routes(who text,file_id uuid,target uuid) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE routes uuid[];
BEGIN
    SELECT array_agg(r.route) INTO routes FROM webos_accounting.route r
    WHERE r.source_project=target AND r.purpose='capital'
      AND NOT EXISTS(SELECT FROM webos_accounting.event e WHERE e.route=r.route)
      AND NOT EXISTS(SELECT FROM webos_accounting.source_decision s WHERE s.route=r.route)
      AND NOT EXISTS(SELECT FROM webos_cap_table.funding f WHERE f.route=r.route);
    DELETE FROM webos_accounting.account_mapping WHERE route=ANY(routes);
    DELETE FROM webos_accounting.route WHERE route=ANY(routes);
    IF NOT EXISTS(SELECT FROM webos_accounting.route r WHERE r.source_project=target AND r.purpose='capital') THEN
        DELETE FROM webos_cap_table.financing_origin o WHERE (o.owner_subject,o.item)=(who,file_id);
    END IF;
END;
$$;

CREATE FUNCTION webos_cap_table.release_retired_project_routes() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF EXISTS(SELECT FROM webos_files.retired_home h WHERE h.subject=OLD.owner_subject) THEN
        PERFORM webos_cap_table.release_unused_routes(OLD.owner_subject,OLD.item,OLD.project);
    END IF;
    RETURN OLD;
END;
$$;
CREATE TRIGGER release_unused_cap_table_routes BEFORE DELETE ON webos_teams.project
FOR EACH ROW WHEN (OLD.kind='cap-table') EXECUTE FUNCTION webos_cap_table.release_retired_project_routes();

CREATE FUNCTION webos_cap_table.purge_unreferenced_editions(who text,file_id uuid,protected bigint[])
RETURNS TABLE(ordinals bigint[],attachments text[],pending boolean)
LANGUAGE plpgsql SET search_path=pg_catalog SET jit=off AS $$
BEGIN
    PERFORM webos_cap_table.release_unused_routes(who,file_id,(
        SELECT p.project FROM webos_teams.project p WHERE (p.owner_subject,p.item,p.kind)=(who,file_id,'cap-table')
    ));
    SELECT array_agg(r.ordinal ORDER BY r.ordinal) INTO ordinals FROM webos_files.revision r
    WHERE (r.subject,r.id)=(who,file_id) AND NOT r.ordinal=ANY(protected);
    pending:=false;
    IF ordinals IS NULL THEN RETURN NEXT; RETURN; END IF;

    PERFORM webos_files.prune_temporal_periods('webos_cap_table.journal_entry',who,file_id,protected);
    PERFORM webos_files.prune_temporal_periods('webos_cap_table.attachment_period',who,file_id,protected);
    WITH removed AS (
        DELETE FROM webos_cap_table.attachment a WHERE (a.subject,a.item)=(who,file_id)
          AND NOT EXISTS(SELECT FROM webos_cap_table.attachment_period p
              WHERE (p.subject,p.item,p.path)=(a.subject,a.item,a.path))
        RETURNING a.digest
    ) SELECT array_agg(DISTINCT digest) INTO attachments FROM removed;
    DELETE FROM webos_cap_table.edition e WHERE (e.subject,e.item)=(who,file_id) AND e.ordinal=ANY(ordinals);

    -- An immutable node can still be shared by a retained envelope, journal
    -- value or normalized split string. Follow all surviving roots first.
    WITH RECURSIVE roots(hash) AS (
        SELECT e.envelope FROM webos_cap_table.edition e WHERE (e.subject,e.item)=(who,file_id)
        UNION
        SELECT j.value FROM webos_cap_table.journal_entry j WHERE (j.subject,j.item)=(who,file_id)
    ), live(hash) AS (
        SELECT hash FROM roots
        UNION
        SELECT m.child FROM live l JOIN webos_cap_table.member m
          ON (m.subject,m.item,m.container)=(who,file_id,l.hash)
    ), unused(hash) AS MATERIALIZED (
        SELECT n.hash FROM webos_cap_table.node n WHERE (n.subject,n.item)=(who,file_id)
        AND NOT EXISTS(SELECT FROM live l WHERE l.hash=n.hash)
    ), removed_members AS (
        DELETE FROM webos_cap_table.member m USING unused u WHERE (m.subject,m.item,m.container)=(who,file_id,u.hash)
    )
    DELETE FROM webos_cap_table.node n USING unused u WHERE (n.subject,n.item,n.hash)=(who,file_id,u.hash);
    RETURN NEXT;
END;
$$;

CREATE FUNCTION webos_cap_table.purge_private_project(who text,file_id uuid) RETURNS text[]
LANGUAGE sql SET search_path=pg_catalog AS $$
    SELECT r.attachments FROM webos_cap_table.purge_unreferenced_editions(who,file_id,'{}') r
$$;

REVOKE ALL ON FUNCTION webos_cap_table.capture_retired_issuers(),webos_cap_table.release_unused_routes(text,uuid,uuid),
    webos_cap_table.release_retired_project_routes(),webos_cap_table.purge_unreferenced_editions(text,uuid,bigint[]),
    webos_cap_table.purge_private_project(text,uuid) FROM PUBLIC;
INSERT INTO webos_files.private_project_cleanup(app,function_schema,function_name,edition_function,capture_full_project)
VALUES('cap-table','webos_cap_table','purge_private_project','purge_unreferenced_editions',false);

COMMIT;
