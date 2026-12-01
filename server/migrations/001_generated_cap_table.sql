BEGIN;
CREATE SCHEMA webos_cap_table;

-- These nodes are scoped to one Files item. Revisions, journal entries and
-- split string slices can refer to the same immutable subtree. Containers have
-- membership rows only. Primitive JSON spellings preserve journal checksums.
CREATE TABLE webos_cap_table.node (
    subject text, item uuid, hash bytea CHECK (octet_length(hash)=32),
    kind text NOT NULL CHECK (kind IN ('object','array','string','number','boolean','null')),
    primitive text,
    PRIMARY KEY (subject,item,hash),
    FOREIGN KEY (subject,item) REFERENCES webos_files.item,
    CHECK ((kind IN ('object','array'))=(primitive IS NULL)),
    CHECK (primitive IS NULL OR json_typeof(primitive::json)=kind)
);
CREATE TABLE webos_cap_table.member (
    subject text, item uuid, container bytea, position integer CHECK (position>0),
    name text, child bytea NOT NULL,
    PRIMARY KEY (subject,item,container,position),
    UNIQUE (subject,item,container,name),
    FOREIGN KEY (subject,item,container) REFERENCES webos_cap_table.node,
    FOREIGN KEY (subject,item,child) REFERENCES webos_cap_table.node
);
CREATE TABLE webos_cap_table.edition (
    subject text, item uuid, ordinal bigint, envelope bytea NOT NULL,
    PRIMARY KEY (subject,item,ordinal),
    FOREIGN KEY (subject,item,ordinal) REFERENCES webos_files.revision(subject,id,ordinal) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (subject,item,envelope) REFERENCES webos_cap_table.node
);
CREATE TABLE webos_cap_table.journal_entry (
    subject text, item uuid, key text CHECK (octet_length(key)<=320), since bigint, until bigint,
    slot integer NOT NULL CHECK (slot>0), value bytea NOT NULL,
    representation text NOT NULL CHECK(representation IN ('value','text','slice')),
    first_character integer CHECK (first_character>0), characters integer CHECK (characters>0),
    PRIMARY KEY (subject,item,key,since),
    FOREIGN KEY (subject,item,since) REFERENCES webos_cap_table.edition DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (subject,item,until) REFERENCES webos_cap_table.edition DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (subject,item,value) REFERENCES webos_cap_table.node,
    CHECK (until>since),
    CHECK ((representation='slice')=(first_character IS NOT NULL) AND (representation='slice')=(characters IS NOT NULL))
);
CREATE UNIQUE INDEX cap_table_current_entry ON webos_cap_table.journal_entry(subject,item,key) WHERE until IS NULL;

CREATE TABLE webos_cap_table.attachment (
    subject text, item uuid, path text CHECK(octet_length(path)<=640), digest text NOT NULL REFERENCES webos_files.content,
    PRIMARY KEY (subject,item,path),
    FOREIGN KEY (subject,item) REFERENCES webos_files.item
);
CREATE TABLE webos_cap_table.attachment_period (
    subject text, item uuid, path text, since bigint, until bigint,
    PRIMARY KEY (subject,item,path,since),
    FOREIGN KEY (subject,item,path) REFERENCES webos_cap_table.attachment,
    FOREIGN KEY (subject,item,since) REFERENCES webos_cap_table.edition DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (subject,item,until) REFERENCES webos_cap_table.edition DEFERRABLE INITIALLY DEFERRED,
    CHECK (until>since)
);
CREATE UNIQUE INDEX cap_table_current_attachment ON webos_cap_table.attachment_period(subject,item,path) WHERE until IS NULL;

ALTER TABLE webos_cap_table.node ENABLE ROW LEVEL SECURITY;
ALTER TABLE webos_cap_table.member ENABLE ROW LEVEL SECURITY;
ALTER TABLE webos_cap_table.edition ENABLE ROW LEVEL SECURITY;
ALTER TABLE webos_cap_table.journal_entry ENABLE ROW LEVEL SECURITY;
ALTER TABLE webos_cap_table.attachment ENABLE ROW LEVEL SECURITY;
ALTER TABLE webos_cap_table.attachment_period ENABLE ROW LEVEL SECURITY;

CREATE FUNCTION webos_cap_table.intern(who text,file_id uuid,body json,depth integer DEFAULT 0)
RETURNS bytea LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE address bytea; kind text; child record; child_address bytea;
BEGIN
    IF depth>64 OR body IS NULL THEN RAISE EXCEPTION 'Invalid Cap Table record depth' USING ERRCODE='22023'; END IF;
    address:=sha256(convert_to(body::text,'UTF8'));
    IF EXISTS(SELECT FROM webos_cap_table.node n WHERE (n.subject,n.item,n.hash)=(who,file_id,address)) THEN
        RETURN address;
    END IF;
    kind:=json_typeof(body);
    INSERT INTO webos_cap_table.node VALUES(who,file_id,address,kind,
        CASE WHEN kind NOT IN ('object','array') THEN body::text END);
    IF kind='object' THEN
        FOR child IN SELECT k,v,pos FROM json_each(body) WITH ORDINALITY a(k,v,pos) LOOP
            child_address:=webos_cap_table.intern(who,file_id,child.v,depth+1);
            INSERT INTO webos_cap_table.member VALUES(who,file_id,address,child.pos,child.k,child_address);
        END LOOP;
    ELSIF kind='array' THEN
        FOR child IN SELECT v,pos FROM json_array_elements(body) WITH ORDINALITY a(v,pos) LOOP
            child_address:=webos_cap_table.intern(who,file_id,child.v,depth+1);
            INSERT INTO webos_cap_table.member VALUES(who,file_id,address,child.pos,NULL,child_address);
        END LOOP;
    END IF;
    RETURN address;
END
$$;

CREATE FUNCTION webos_cap_table.render(who text,file_id uuid,address bytea) RETURNS text
LANGUAGE plpgsql STABLE SET search_path=pg_catalog AS $$
DECLARE node webos_cap_table.node; children text;
BEGIN
    SELECT n.* INTO STRICT node FROM webos_cap_table.node n WHERE (n.subject,n.item,n.hash)=(who,file_id,address);
    IF node.kind IN ('object','array') THEN
        SELECT string_agg(CASE WHEN m.name IS NOT NULL THEN to_json(m.name)::text||':' ELSE '' END
                          ||webos_cap_table.render(who,file_id,m.child),',' ORDER BY m.position)
        INTO children FROM webos_cap_table.member m WHERE (m.subject,m.item,m.container)=(who,file_id,address);
        IF node.kind='object' THEN RETURN '{'||coalesce(children,'')||'}'; END IF;
        RETURN '['||coalesce(children,'')||']';
    END IF;
    RETURN node.primitive;
END
$$;

CREATE FUNCTION webos_cap_table.ledger_rows(doc jsonb)
RETURNS TABLE(key text,slot integer,body jsonb,part_group text,part_number integer)
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $$
    SELECT e->>0,n::integer,e->1,part[1],part[2]::integer
    FROM jsonb_array_elements(doc->'ledger') WITH ORDINALITY a(e,n)
    LEFT JOIN LATERAL regexp_match(e->>0,'^(.+):part:?([0-9]{1,6})$') part ON true
$$;

CREATE FUNCTION webos_cap_table.decode_value(value jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog AS $$
    SELECT CASE WHEN jsonb_typeof(value)='string' THEN (value#>>'{}')::jsonb ELSE value END
$$;

CREATE FUNCTION webos_cap_table.validate_audit_parts(doc jsonb,ledger jsonb) RETURNS void
LANGUAGE plpgsql STABLE SET search_path=pg_catalog AS $$
DECLARE group_row record; manifest jsonb;
BEGIN
    FOR group_row IN
        SELECT l.part_group,count(*) AS parts,min(l.part_number) AS first,max(l.part_number) AS last,
            string_agg(l.body#>>'{}','' ORDER BY l.part_number) AS payload
        FROM webos_cap_table.ledger_rows(doc) l
        WHERE l.part_group ~ '^captable:[A-Za-z0-9_-]+:audit:v1:[a-f0-9-]{36}:(blob|node|intent)$'
        GROUP BY l.part_group
    LOOP
        manifest:=webos_cap_table.decode_value(ledger->group_row.part_group);
        IF manifest->'parts' IS DISTINCT FROM to_jsonb(group_row.parts)
            OR group_row.first<>0 OR group_row.last<>group_row.parts-1
            OR manifest->>'digest' IS DISTINCT FROM encode(sha256(convert_to(group_row.payload,'UTF8')),'hex') THEN
            RAISE EXCEPTION 'Cap Table audit parts differ from their published digest' USING ERRCODE='22023';
        END IF;
    END LOOP;
    IF EXISTS(
        SELECT FROM webos_cap_table.ledger_rows(doc) l
        WHERE l.key ~ '^captable:[A-Za-z0-9_-]+:audit:v1:[a-f0-9-]{36}:(blob|node|intent)$'
          AND webos_cap_table.decode_value(l.body)?'parts'
          AND NOT ledger?(l.key||':part:0')
    ) THEN RAISE EXCEPTION 'A published Cap Table audit part is missing' USING ERRCODE='22023'; END IF;
END
$$;

CREATE FUNCTION webos_cap_table.base36(value bigint) RETURNS text
LANGUAGE plpgsql IMMUTABLE STRICT SET search_path=pg_catalog AS $$
DECLARE digits constant text:='0123456789abcdefghijklmnopqrstuvwxyz'; n bigint:=value; output text:='';
BEGIN
    LOOP
        output:=substr(digits,(n%36)::integer+1,1)||output;
        n:=n/36;
        EXIT WHEN n=0;
    END LOOP;
    RETURN output;
END
$$;

-- The native collection marker uses FNV-1a over JavaScript UTF-16 code units.
CREATE FUNCTION webos_cap_table.collection_digest(raw text) RETURNS text
LANGUAGE plpgsql IMMUTABLE STRICT SET search_path=pg_catalog AS $$
DECLARE c text; code integer; units bigint:=0; h bigint:=2166136261;
BEGIN
    FOREACH c IN ARRAY string_to_array(raw,NULL) LOOP
        code:=ascii(c);
        IF code>65535 THEN
            code:=code-65536;
            h:=((h # (55296+code/1024))*16777619)%4294967296;
            code:=56320+code%1024;
            units:=units+1;
        END IF;
        h:=((h # code)*16777619)%4294967296;
        units:=units+1;
    END LOOP;
    RETURN webos_cap_table.base36(units)||'.'||webos_cap_table.base36(h);
END
$$;

CREATE FUNCTION webos_cap_table.current_value(ledger jsonb, base text) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog AS $$
DECLARE initial jsonb; node jsonb; next jsonb; pointer text; seen text[]:='{}'; value jsonb; raw text;
    pieces integer; generation text; chunk jsonb;
BEGIN
    initial:=webos_cap_table.decode_value(ledger->base);
    node:=initial;
    pointer:=coalesce(node->>'__captableRevision','initial');
    LOOP
        IF pointer=ANY(seen) OR pointer<>'initial' AND pointer !~ '^[a-f0-9-]{36}$' THEN
            RAISE EXCEPTION 'Invalid Cap Table journal revision chain' USING ERRCODE='22023';
        END IF;
        seen:=array_append(seen,pointer);
        next:=webos_cap_table.decode_value(ledger->(base||':revision:'||pointer||':next'));
        EXIT WHEN next IS NULL OR next='null';
        IF jsonb_typeof(next) IS DISTINCT FROM 'array' OR jsonb_typeof(next#>'{0,__captableRevision}') IS DISTINCT FROM 'string' THEN
            RAISE EXCEPTION 'Invalid Cap Table journal revision link' USING ERRCODE='22023';
        END IF;
        node:=next->0;
        pointer:=node->>'__captableRevision';
    END LOOP;
    IF node->'deleted'='true' THEN RETURN NULL; END IF;
    IF pointer='initial' THEN value:=initial;
    ELSE
        value:=webos_cap_table.decode_value(ledger->(base||':revision:'||pointer||':value'));
        IF value IS NULL OR value='null' THEN
            RAISE EXCEPTION 'Missing Cap Table journal revision' USING ERRCODE='22023';
        END IF;
    END IF;
    IF jsonb_typeof(value->'__parts')='number' THEN
        pieces:=(value->>'__parts')::integer;
        IF pieces NOT BETWEEN 1 AND 2000 THEN RAISE EXCEPTION 'Invalid split journal value' USING ERRCODE='22023'; END IF;
        IF value?'generation' AND coalesce(value->>'generation','') !~ '^[a-f0-9-]{36}$' THEN
            RAISE EXCEPTION 'Invalid Cap Table collection generation' USING ERRCODE='22023';
        END IF;
        generation:=coalesce(':generation:'||(value->>'generation'),'');
        raw:='';
        FOR i IN 1..pieces LOOP
            chunk:=ledger->(base||generation||':part'||i);
            IF jsonb_typeof(chunk) IS DISTINCT FROM 'string' THEN
                RAISE EXCEPTION 'A split Cap Table journal value is incomplete' USING ERRCODE='22023';
            END IF;
            raw:=raw||(chunk#>>'{}');
        END LOOP;
        IF value?'digest' AND value->>'digest' IS DISTINCT FROM webos_cap_table.collection_digest(raw) THEN
            RAISE EXCEPTION 'Cap Table collection parts differ from their published digest' USING ERRCODE='22023';
        END IF;
        RETURN raw::jsonb;
    END IF;
    RETURN value;
END
$$;

CREATE FUNCTION webos_cap_table.audit_blob(ledger jsonb,base text) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog AS $$
DECLARE manifest jsonb:=webos_cap_table.decode_value(ledger->base); raw text; parts integer;
BEGIN
    IF jsonb_typeof(manifest->'parts') IS DISTINCT FROM 'number' THEN RETURN manifest; END IF;
    parts:=(manifest->>'parts')::integer;
    IF parts NOT BETWEEN 1 AND 2000 THEN
        RAISE EXCEPTION 'Invalid Cap Table audit part count' USING ERRCODE='22023';
    END IF;
    SELECT string_agg(ledger->>(base||':part:'||i),''
       ORDER BY i) INTO raw FROM generate_series(0,parts-1) i;
    IF raw IS NULL OR manifest->>'digest' IS DISTINCT FROM encode(sha256(convert_to(raw,'UTF8')),'hex') THEN
        RAISE EXCEPTION 'Invalid Cap Table audit checksum' USING ERRCODE='22023';
    END IF;
    RETURN raw::jsonb;
END
$$;

CREATE FUNCTION webos_cap_table.audit_history(issuer text,ledger jsonb)
RETURNS TABLE(sequence integer,event jsonb)
LANGUAGE plpgsql STABLE SET search_path=pg_catalog AS $$
DECLARE prefix text:='captable:'||issuer||':audit:v1'; head jsonb;
    node jsonb; decision jsonb; id text; visited text[]:='{}'; total integer:=0;
BEGIN
    head:=webos_cap_table.current_value(ledger,prefix);
    IF head IS NULL THEN RETURN; END IF;
    IF head->'version' IS DISTINCT FROM '1' OR jsonb_typeof(head->'count') IS DISTINCT FROM 'number'
       OR (head->>'count')::numeric NOT BETWEEN 1 AND 100000
       OR jsonb_typeof(head->'latest') IS DISTINCT FROM 'string'
       OR head->'pending' IS DISTINCT FROM '[]' THEN
        RAISE EXCEPTION 'Cap Table audit head is invalid or still pending' USING ERRCODE='22023';
    END IF;
    id:=head->>'latest';
    WHILE id IS NOT NULL LOOP
        IF id=ANY(visited) OR id !~ '^[a-f0-9-]{36}$' OR total>=(head->>'count')::integer THEN
            RAISE EXCEPTION 'Invalid Cap Table audit order' USING ERRCODE='22023';
        END IF;
        visited:=array_append(visited,id);
        node:=webos_cap_table.audit_blob(ledger,prefix||':'||id||':node');
        event:=webos_cap_table.audit_blob(ledger,prefix||':'||id||':blob');
        decision:=webos_cap_table.current_value(ledger,prefix||':'||id||':decision');
        IF node->>'id' IS DISTINCT FROM id OR event->>'id' IS DISTINCT FROM id
            OR node->>'companyId' IS DISTINCT FROM issuer OR event->>'companyId' IS DISTINCT FROM issuer
            OR jsonb_typeof(event->'changes') IS DISTINCT FROM 'array'
            OR node->'operation' IS DISTINCT FROM event->'operation'
            OR coalesce(decision->>'status','') NOT IN ('completed','compensated','rejected') THEN
            RAISE EXCEPTION 'Cap Table audit event or decision is incomplete' USING ERRCODE='22023';
        END IF;
        total:=total+1;
        sequence:=total;
        event:=event||jsonb_build_object('outcome',decision);
        RETURN NEXT;
        id:=node->>'previous';
    END LOOP;
    IF total<>(head->>'count')::integer THEN
        RAISE EXCEPTION 'Cap Table audit history count differs' USING ERRCODE='22023';
    END IF;
END
$$;

CREATE FUNCTION webos_cap_table.backups(doc jsonb,ledger jsonb)
RETURNS TABLE(issuer text,backup jsonb,restore_points jsonb)
LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
    SELECT e->>'id',e->'backup',webos_cap_table.current_value(ledger,'captable:'||(e->>'id')||':restorePoints:v1')
    FROM jsonb_array_elements(CASE WHEN doc->>'format'='captable-portfolio' THEN doc->'companies' ELSE '[]' END) e
    UNION ALL
    SELECT active,doc->'backup',webos_cap_table.current_value(ledger,'captable:'||active||':restorePoints:v1')
    FROM (SELECT webos_cap_table.current_value(ledger,'captable:companies:v1')->>'activeId') a(active)
    WHERE doc->>'format' IS DISTINCT FROM 'captable-portfolio'
$$;

CREATE FUNCTION webos_cap_table.validate_project(doc jsonb, ledger jsonb) RETURNS void
LANGUAGE plpgsql STABLE SET search_path=pg_catalog AS $$
DECLARE registry jsonb; b record; shell jsonb; collection text; entries jsonb; stored jsonb;
    events jsonb;
BEGIN
    IF jsonb_typeof(doc) IS DISTINCT FROM 'object' OR doc->'app' IS DISTINCT FROM '"cap-table"'
       OR doc->'version' IS DISTINCT FROM '1' OR jsonb_typeof(doc->'projectId') IS DISTINCT FROM 'string'
       OR doc->>'projectId' !~ '^[A-Za-z0-9_-]{1,128}$'
       OR jsonb_typeof(doc->'files') IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION 'Invalid Cap Table project or schema' USING ERRCODE='22023';
    END IF;
    registry:=webos_cap_table.current_value(ledger,'captable:companies:v1');
    IF jsonb_typeof(registry->'companies') IS DISTINCT FROM 'array'
       OR jsonb_array_length(registry->'companies') NOT BETWEEN 1 AND 250
       OR jsonb_typeof(registry->'activeId') IS DISTINCT FROM 'string'
       OR NOT EXISTS(SELECT FROM jsonb_array_elements(registry->'companies') e WHERE e->'id'=registry->'activeId')
       OR EXISTS(SELECT FROM jsonb_array_elements(registry->'companies') e
            WHERE jsonb_typeof(e->'id') IS DISTINCT FROM 'string' OR e->>'id' !~ '^[A-Za-z0-9_-]{1,128}$')
       OR EXISTS(SELECT e->>'id' FROM jsonb_array_elements(registry->'companies') e GROUP BY 1 HAVING count(*)>1) THEN
        RAISE EXCEPTION 'Invalid Cap Table issuer registry' USING ERRCODE='22023';
    END IF;
    IF jsonb_array_length(registry->'companies')=1 THEN
        IF doc?'companies' OR doc?'activeCompanyId' OR doc?'format' OR jsonb_typeof(doc->'backup') IS DISTINCT FROM 'object' THEN
            RAISE EXCEPTION 'Expected one Cap Table backup' USING ERRCODE='22023';
        END IF;
    ELSIF doc->>'format' IS DISTINCT FROM 'captable-portfolio' OR doc->'activeCompanyId' IS DISTINCT FROM registry->'activeId'
       OR doc?'backup' OR jsonb_typeof(doc->'companies') IS DISTINCT FROM 'array'
       OR (SELECT jsonb_agg(e->'id' ORDER BY n) FROM jsonb_array_elements(doc->'companies') WITH ORDINALITY a(e,n))
         IS DISTINCT FROM (SELECT jsonb_agg(e->'id' ORDER BY n) FROM jsonb_array_elements(registry->'companies') WITH ORDINALITY a(e,n)) THEN
        RAISE EXCEPTION 'Cap Table portfolio differs from the issuer registry' USING ERRCODE='22023';
    END IF;
    FOR b IN SELECT * FROM webos_cap_table.backups(doc,ledger) LOOP
        shell:=b.backup->'company';
        IF b.backup->'app' IS DISTINCT FROM '"captable"' OR b.backup->'version' IS DISTINCT FROM '1'
           OR jsonb_typeof(shell) IS DISTINCT FROM 'object' OR shell->>'currency' !~ '^[A-Z]{3}$'
           OR jsonb_typeof(shell->'currency') IS DISTINCT FROM 'string'
           OR (b.restore_points IS NOT NULL AND jsonb_typeof(b.restore_points)<>'array') THEN
            RAISE EXCEPTION 'Invalid Cap Table issuer backup' USING ERRCODE='22023';
        END IF;
        FOREACH collection IN ARRAY ARRAY['classes','stakeholders','securities','scenarios','exits','hiring','activity'] LOOP
            entries:=b.backup->collection;
            IF jsonb_typeof(entries) IS DISTINCT FROM 'array' OR jsonb_array_length(entries)>25000 THEN
                RAISE EXCEPTION 'Invalid Cap Table collection %',collection USING ERRCODE='22023';
            END IF;
            IF collection IN ('stakeholders','classes','securities') AND (
                EXISTS(SELECT FROM jsonb_array_elements(entries) e WHERE jsonb_typeof(e->'id') IS DISTINCT FROM 'string'
                         OR e->>'id' !~ '^[A-Za-z0-9_-]{1,128}$')
                OR EXISTS(SELECT e->>'id' FROM jsonb_array_elements(entries) e GROUP BY 1 HAVING count(*)>1)
            ) THEN RAISE EXCEPTION 'Invalid or duplicate Cap Table record ID in %',collection USING ERRCODE='22023'; END IF;
            -- A collection's current journal revision and exported projection
            -- must agree. An unset collection represents an empty list.
            IF collection IN ('stakeholders','classes','securities') THEN
                stored:=webos_cap_table.current_value(ledger,'captable:'||b.issuer||':'||collection||':v1');
                IF coalesce(stored,'[]') IS DISTINCT FROM entries THEN
                    RAISE EXCEPTION 'Cap Table % differs from the journal',collection USING ERRCODE='22023';
                END IF;
            END IF;
        END LOOP;
        IF EXISTS(SELECT FROM jsonb_array_elements(b.backup->'securities') s
            WHERE jsonb_typeof(s->'kind') IS DISTINCT FROM 'string' OR (s->>'kind') NOT IN ('shares','option','rsu','warrant','safe','note')
              OR NOT EXISTS(SELECT FROM jsonb_array_elements(b.backup->'stakeholders') h WHERE h->'id'=s->'stakeholderId')
              OR nullif(s->>'classId','') IS NOT NULL
                   AND NOT EXISTS(SELECT FROM jsonb_array_elements(b.backup->'classes') c WHERE c->'id'=s->'classId')) THEN
            RAISE EXCEPTION 'A Cap Table security refers to a missing holder or class' USING ERRCODE='22023';
        END IF;
        IF EXISTS(SELECT FROM jsonb_array_elements(b.backup->'securities') s WHERE s->>'kind'='shares' AND (
            jsonb_typeof(s->'quantity') IS DISTINCT FROM 'number'
            OR CASE WHEN jsonb_typeof(s->'quantity')='number' THEN (s->'quantity')::numeric NOT BETWEEN 1 AND 9007199254740991
                OR (s->'quantity')::numeric<>trunc((s->'quantity')::numeric) ELSE true END
            OR CASE WHEN jsonb_typeof(s->'pricePerShare')='number' THEN (s->'pricePerShare')::numeric<0 ELSE true END
            OR s?'cashInvested' AND CASE WHEN jsonb_typeof(s->'cashInvested')='number'
                THEN (s->'cashInvested')::numeric<0 ELSE true END
            OR NOT EXISTS(SELECT FROM jsonb_array_elements(b.backup->'classes') c WHERE c->'id'=s->'classId')
            OR coalesce(s->>'date','') !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            OR NOT pg_input_is_valid(s->>'date','date')
        )) THEN RAISE EXCEPTION 'Invalid quantity, issue date, class or price for issued shares' USING ERRCODE='22023'; END IF;
        SELECT coalesce(jsonb_agg(a.event ORDER BY a.sequence),'[]') INTO events
        FROM webos_cap_table.audit_history(b.issuer,ledger) a;
        IF b.backup?'auditArchive' AND (b.backup#>'{auditArchive,app}' IS DISTINCT FROM '"captable-audit"'
           OR b.backup#>'{auditArchive,version}' IS DISTINCT FROM '1'
           OR b.backup#>>'{auditArchive,companyId}' IS DISTINCT FROM b.issuer
           OR b.backup#>'{auditArchive,events}' IS DISTINCT FROM events) THEN
            RAISE EXCEPTION 'The exported Cap Table audit history differs from the journal' USING ERRCODE='22023';
        END IF;
    END LOOP;
END
$$;

CREATE FUNCTION webos_cap_table.project_backup(backup jsonb,issuer text,ledger jsonb,generate boolean)
RETURNS jsonb LANGUAGE plpgsql STABLE SET search_path=pg_catalog AS $$
DECLARE document jsonb:=backup; collection text; stored jsonb;
BEGIN
    FOREACH collection IN ARRAY ARRAY['company','classes','stakeholders','securities','scenarios','exits','hiring','activity'] LOOP
        stored:=webos_cap_table.current_value(ledger,'captable:'||issuer||':'||collection||':v1');
        IF collection<>'company' THEN stored:=coalesce(stored,'[]'); END IF;
        IF generate AND NOT document?collection THEN
            document:=document||jsonb_build_object(collection,stored);
        ELSIF NOT generate AND document->collection=stored THEN
            document:=document-collection;
        END IF;
    END LOOP;
    IF document?'auditArchive' THEN
        IF generate THEN
            SELECT jsonb_set(document,'{auditArchive,events}',coalesce(jsonb_agg(event ORDER BY sequence),'[]'),true)
            INTO document FROM webos_cap_table.audit_history(issuer,ledger);
        ELSE document:=document#-'{auditArchive,events}'; END IF;
    END IF;
    RETURN document;
END
$$;

CREATE FUNCTION webos_cap_table.project_envelope(doc jsonb,ledger jsonb,generate boolean) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
    SELECT CASE WHEN doc->>'format'='captable-portfolio' THEN
        jsonb_set(doc,'{companies}',(SELECT jsonb_agg(jsonb_set(e,'{backup}',
                webos_cap_table.project_backup(e->'backup',e->>'id',ledger,generate),false) ORDER BY n)
            FROM jsonb_array_elements(doc->'companies') WITH ORDINALITY a(e,n)),false)
        ELSE jsonb_set(doc,'{backup}',webos_cap_table.project_backup(doc->'backup',
            webos_cap_table.current_value(ledger,'captable:companies:v1')->>'activeId',ledger,generate),false)
        END
$$;

CREATE FUNCTION webos_cap_table.attachment_refs(doc jsonb,ledger jsonb) RETURNS TABLE(path text,size jsonb)
LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
    WITH sources AS (
        SELECT backup AS book FROM webos_cap_table.backups(doc,ledger)
        UNION ALL
        SELECT point->'data' FROM webos_cap_table.backups(doc,ledger) b CROSS JOIN LATERAL jsonb_array_elements(b.restore_points) point
    )
    SELECT a->>'path',a->'size' FROM sources b
    CROSS JOIN LATERAL (SELECT s AS record FROM jsonb_array_elements(b.book->'securities') s
        UNION ALL SELECT v FROM jsonb_array_elements(b.book#>'{company,valuations}') v) entry
    CROSS JOIN LATERAL jsonb_array_elements(nullif(entry.record->'attachments','null')) a
$$;

CREATE FUNCTION webos_cap_table.store_attachments(who text,file_id uuid,current_edition bigint,doc jsonb,ledger jsonb)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE ref record; raw bytea; checksum text;
BEGIN
    FOR ref IN
        WITH declared AS (SELECT * FROM webos_cap_table.attachment_refs(doc,ledger)),
        supplied AS (SELECT f.key AS path,f.value AS encoded FROM jsonb_each(doc->'files') f)
        SELECT path,min(d.size::text)::jsonb AS size,e.encoded,count(d.size)=count(*) AND count(DISTINCT d.size)=1 AS valid_size
        FROM declared d FULL JOIN supplied e USING(path) GROUP BY path,e.encoded
    LOOP
        IF NOT ref.valid_size OR jsonb_typeof(ref.size) IS DISTINCT FROM 'number'
           OR jsonb_typeof(ref.encoded) IS DISTINCT FROM 'string' OR ref.path IS NULL OR octet_length(ref.path)>640
           OR ref.path !~ '^captable-attachments/[^/[:cntrl:]]+/[^/[:cntrl:]]+/[^/[:cntrl:]]+$'
           OR ref.path ~ '(^|/)[.]{1,2}(/|$)' OR strpos(ref.path,chr(92))>0 THEN
            RAISE EXCEPTION 'Missing, unreferenced or unsafe Cap Table attachment' USING ERRCODE='22023';
        END IF;
        raw:=decode(ref.encoded#>>'{}','base64');
        IF octet_length(raw)>26214400 OR ref.size IS DISTINCT FROM to_jsonb(octet_length(raw))
           OR replace(encode(raw,'base64'),chr(10),'') IS DISTINCT FROM ref.encoded#>>'{}' THEN
            RAISE EXCEPTION 'Cap Table attachment differs from its declared size or encoding' USING ERRCODE='22023';
        END IF;
        checksum:=encode(sha256(raw),'hex');
        IF EXISTS(SELECT FROM webos_cap_table.attachment a WHERE (a.subject,a.item,a.path)=(who,file_id,ref.path)
                  AND a.digest<>checksum) THEN
            RAISE EXCEPTION 'A replacement document needs a new attachment path' USING ERRCODE='WF409';
        END IF;
        INSERT INTO webos_files.content(bytes) VALUES(raw) ON CONFLICT(digest) DO NOTHING;
        IF NOT EXISTS(SELECT FROM webos_files.content c WHERE c.digest=checksum AND c.bytes=raw) THEN
            RAISE EXCEPTION 'Cap Table attachment digest differs from the original' USING ERRCODE='22023';
        END IF;
        INSERT INTO webos_cap_table.attachment VALUES(who,file_id,ref.path,checksum) ON CONFLICT DO NOTHING;
    END LOOP;
    UPDATE webos_cap_table.attachment_period a SET until=current_edition
    WHERE (a.subject,a.item)=(who,file_id) AND a.until IS NULL AND NOT (doc->'files')?a.path;
    INSERT INTO webos_cap_table.attachment_period(subject,item,path,since)
    SELECT who,file_id,f.path,current_edition FROM jsonb_object_keys(doc->'files') f(path)
    WHERE NOT EXISTS(SELECT FROM webos_cap_table.attachment_period a
          WHERE (a.subject,a.item,a.path)=(who,file_id,f.path) AND a.until IS NULL);
END
$$;

CREATE FUNCTION webos_cap_table.read_shell(who text,file_id uuid,edition bigint) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
    SELECT webos_cap_table.render(who,file_id,e.envelope)::jsonb FROM webos_cap_table.edition e
    WHERE (e.subject,e.item,e.ordinal)=(who,file_id,edition)
$$;

CREATE FUNCTION webos_cap_table.read_ledger(who text,file_id uuid,edition bigint)
RETURNS TABLE(key text,slot integer,body jsonb)
LANGUAGE sql STABLE SET search_path=pg_catalog SET jit=off AS $$
    WITH rendered AS MATERIALIZED (
        SELECT j.value,webos_cap_table.render(who,file_id,j.value) AS raw
        FROM (SELECT DISTINCT value FROM webos_cap_table.journal_entry r
              WHERE (r.subject,r.item)=(who,file_id) AND r.since<=edition AND (r.until IS NULL OR r.until>edition)) j
    )
    SELECT j.key,j.slot,CASE j.representation
            WHEN 'text' THEN to_jsonb(r.raw) WHEN 'slice' THEN to_jsonb(substr(r.raw,j.first_character,j.characters))
            ELSE r.raw::jsonb END
    FROM webos_cap_table.journal_entry j JOIN rendered r ON r.value=j.value
    WHERE (j.subject,j.item)=(who,file_id) AND j.since<=edition AND (j.until IS NULL OR j.until>edition)
$$;

CREATE FUNCTION webos_cap_table.read_envelope(who text,file_id uuid,edition bigint) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog SET jit=off AS $$
    SELECT webos_cap_table.project_envelope(webos_cap_table.read_shell(who,file_id,edition),
        (SELECT coalesce(jsonb_object_agg(key,body),'{}') FROM webos_cap_table.read_ledger(who,file_id,edition)),true)
$$;

CREATE FUNCTION webos_cap_table.read_native(who text,file_id uuid,edition bigint) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog SET jit=off AS $$
    WITH journal AS (
        SELECT coalesce(jsonb_agg(jsonb_build_array(key,body) ORDER BY slot),'[]') AS portable,
            coalesce(jsonb_object_agg(key,body),'{}') AS entries
        FROM webos_cap_table.read_ledger(who,file_id,edition)
    )
    SELECT webos_cap_table.project_envelope(webos_cap_table.read_shell(who,file_id,edition),journal.entries,true)
      || jsonb_build_object('ledger',journal.portable,
      'files',coalesce((SELECT jsonb_object_agg(p.path,replace(encode(c.bytes,'base64'),chr(10),''))
        FROM webos_cap_table.attachment_period p JOIN webos_cap_table.attachment a USING(subject,item,path)
        JOIN webos_files.content c ON c.digest=a.digest
        WHERE (p.subject,p.item)=(who,file_id) AND p.since<=edition AND (p.until IS NULL OR p.until>edition)),'{}'))
    FROM journal
$$;

CREATE FUNCTION webos_cap_table.write_native(who text,file_id uuid,edition bigint,doc jsonb)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog SET jit=off AS $$
DECLARE ledger jsonb; previous jsonb;
BEGIN
    IF jsonb_typeof(doc->'ledger') IS DISTINCT FROM 'array' OR jsonb_array_length(doc->'ledger')>100000
      OR EXISTS(SELECT FROM jsonb_array_elements(doc->'ledger') e WHERE jsonb_typeof(e) IS DISTINCT FROM 'array'
            OR jsonb_array_length(e)<>2 OR jsonb_typeof(e->0) IS DISTINCT FROM 'string'
            OR e->>0 !~ '^captable:[A-Za-z0-9:_-]+$' OR octet_length(e->>0)>300)
      OR EXISTS(SELECT key FROM webos_cap_table.ledger_rows(doc) GROUP BY key HAVING count(*)>1)
      OR EXISTS(SELECT FROM webos_cap_table.ledger_rows(doc) l WHERE l.part_group IS NOT NULL
            AND (jsonb_typeof(l.body)<>'string' OR length(l.body#>>'{}') NOT BETWEEN 1 AND 400000)) THEN
        RAISE EXCEPTION 'Invalid Cap Table journal entries' USING ERRCODE='22023';
    END IF;
    SELECT coalesce(jsonb_object_agg(key,body),'{}') INTO ledger FROM webos_cap_table.ledger_rows(doc);
    PERFORM webos_cap_table.validate_project(doc,ledger);
    PERFORM webos_cap_table.validate_audit_parts(doc,ledger);
    previous:=webos_cap_table.read_shell(who,file_id,edition-1);
    IF previous IS NOT NULL AND previous->'projectId' IS DISTINCT FROM doc->'projectId' THEN
        RAISE EXCEPTION 'Cap Table project identity cannot change' USING ERRCODE='WF409';
    END IF;
    INSERT INTO webos_cap_table.edition VALUES(who,file_id,edition,
        webos_cap_table.intern(who,file_id,webos_cap_table.project_envelope(doc-'files'-'ledger',ledger,false)::json));
    WITH incoming AS MATERIALIZED (
        SELECT * FROM webos_cap_table.ledger_rows(doc)
    ), groups AS MATERIALIZED (
        SELECT part_group,string_agg(body#>>'{}','' ORDER BY part_number) AS raw
        FROM incoming i WHERE part_group IS NOT NULL GROUP BY part_group
    ), targets AS MATERIALIZED (
        SELECT g.part_group,webos_cap_table.intern(who,file_id,g.raw::json) AS address FROM groups g
    ), normalized AS MATERIALIZED (
        SELECT i.key,i.slot,t.address AS value,'slice'::text AS representation,
            (1+coalesce(sum(length(i.body#>>'{}')) OVER(PARTITION BY i.part_group ORDER BY i.part_number ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING),0))::integer AS first_character,
            length(i.body#>>'{}') AS characters
        FROM incoming i JOIN targets t USING(part_group)
        UNION ALL
        SELECT i.key,i.slot,webos_cap_table.intern(who,file_id,CASE WHEN jsonb_typeof(i.body)='string'
                THEN (i.body#>>'{}')::json ELSE i.body::json END),
            CASE WHEN jsonb_typeof(i.body)='string' THEN 'text' ELSE 'value' END,NULL,NULL
        FROM incoming i WHERE i.part_group IS NULL
    ), ended AS (
        UPDATE webos_cap_table.journal_entry j SET until=edition WHERE (j.subject,j.item)=(who,file_id) AND j.until IS NULL
        AND NOT EXISTS(SELECT FROM normalized n WHERE n.key=j.key AND (n.slot,n.value,n.representation,n.first_character,n.characters)
            IS NOT DISTINCT FROM (j.slot,j.value,j.representation,j.first_character,j.characters))
        RETURNING j.key
    )
    INSERT INTO webos_cap_table.journal_entry(subject,item,key,since,slot,value,representation,first_character,characters)
    SELECT who,file_id,n.key,edition,n.slot,n.value,n.representation,n.first_character,n.characters
    FROM normalized n LEFT JOIN ended e USING(key)
    WHERE e.key IS NOT NULL OR NOT EXISTS(SELECT FROM webos_cap_table.journal_entry j
        WHERE (j.subject,j.item,j.key)=(who,file_id,n.key) AND j.until IS NULL);
    PERFORM webos_cap_table.store_attachments(who,file_id,edition,doc,ledger);
END
$$;

CREATE VIEW webos_cap_table.native_editions AS SELECT e.subject AS owner_subject,e.item,e.ordinal,
    webos_cap_table.read_shell(e.subject,e.item,e.ordinal)->>'projectId' AS document_key
    FROM webos_cap_table.edition e;
INSERT INTO webos_files.project_codec VALUES('cap-table/1-json-1','cap-table','webos_cap_table','write_native','read_native');
INSERT INTO webos_files.project_extension VALUES('.captable','cap-table/1-json-1');
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA webos_cap_table FROM PUBLIC;
COMMIT;
