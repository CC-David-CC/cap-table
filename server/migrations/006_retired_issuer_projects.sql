BEGIN;

CREATE OR REPLACE FUNCTION webos_cap_table.my_issuer_roles() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE who text:=webos_teams.actor('read');
BEGIN
    IF NOT webos_files.preview_available('cap-table') THEN RAISE EXCEPTION 'Cap Table preview unavailable' USING ERRCODE='42501'; END IF;
    RETURN coalesce((
        SELECT jsonb_agg(jsonb_build_object('business',g.business,'name',b.name,'project',g.project,'issuer',g.issuer,'role',g.role)
            ORDER BY b.name,g.issuer,g.role,g.project)
        FROM (SELECT DISTINCT business,project,issuer,role FROM webos_cap_table.viewer_scope WHERE viewer=who) g
        JOIN webos_teams.business b ON b.id=g.business
        JOIN webos_teams.project p USING(business,project)
        WHERE (webos_teams.archived_project_read(g.business,g.project,'cap-table','cap-table.'||g.role)).id IS NOT NULL
            OR (
                EXISTS(SELECT FROM webos_teams.member m
                       JOIN webos_files.home h ON h.subject=m.subject AND h.enabled AND h.state='ready'
                       JOIN webos_files.home_permission hp ON (hp.subject,hp.operation,hp.allowed)=(h.subject,'read',true)
                       WHERE (m.business,m.subject,m.role)=(p.business,p.owner_subject,'manager'))
                AND webos_teams.available_to(p.owner_subject) AND webos_files.app_available_to('cap-table',p.owner_subject)
            )
    ),'[]');
END
$$;

CREATE OR REPLACE FUNCTION webos_cap_table.issuer_access(team uuid,project_id uuid,issuer_id text,mode text,operation text)
RETURNS webos_files.current_entry LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE who text:=webos_teams.actor(operation); binding webos_teams.project; entry webos_files.current_entry;
BEGIN
    IF mode IS NULL OR mode NOT IN ('finance','investor','employee') OR NOT webos_files.preview_available('cap-table') THEN
        RAISE EXCEPTION 'Cap Table issuer access unavailable' USING ERRCODE='42501';
    END IF;
    PERFORM FROM webos_cap_table.viewer_scope s
      WHERE (s.business,s.project,s.viewer,s.issuer,s.role)=(team,project_id,who,issuer_id,mode) FOR SHARE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Cap Table issuer access unavailable' USING ERRCODE='42501'; END IF;
    IF operation='read' THEN
        entry:=webos_teams.archived_project_read(team,project_id,'cap-table','cap-table.'||mode);
        IF entry.id IS NOT NULL THEN RETURN entry; END IF;
    END IF;
    binding:=webos_teams.assigned_project(team,project_id,'cap-table','cap-table.'||mode,operation);
    IF NOT webos_files.app_available_to('cap-table',binding.owner_subject) THEN
        RAISE EXCEPTION 'Cap Table issuer access unavailable' USING ERRCODE='42501';
    END IF;
    entry:=webos_cap_table.catalog_entry(binding.owner_subject,binding.item,'cap-table/1-json-1');
    IF entry.id IS NULL THEN
        SELECT * INTO STRICT entry FROM webos_files.current_entry e
        WHERE (e.subject,e.id)=(binding.owner_subject,binding.item);
    END IF;
    RETURN entry;
END
$$;

COMMIT;
