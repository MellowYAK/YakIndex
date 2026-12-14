"""Immutable, root-scoped raster attachments stored with the project database."""
import base64,hashlib
from .workspace import uid,now
from .future_features import row,event,text
SCHEMA=[
"CREATE TABLE feature_image(id TEXT PRIMARY KEY,feature_id TEXT NOT NULL REFERENCES future_feature(id),root_id TEXT NOT NULL REFERENCES root(id),name TEXT NOT NULL,mime TEXT NOT NULL,sha256 TEXT NOT NULL,content BLOB NOT NULL,created_at TEXT NOT NULL,UNIQUE(feature_id,sha256,name))"
]
MIMES={"image/png","image/jpeg","image/gif","image/webp"}
def metadata(s,rid,fid):
    row(s.conn,rid,fid)
    return [dict(r) for r in s.conn.execute("""WITH RECURSIVE family(id) AS (SELECT ? UNION SELECT f.id FROM future_feature f JOIN family x ON f.merged_into=x.id WHERE f.root_id=?) SELECT i.id,i.feature_id,i.name,i.mime,i.sha256,length(i.content) AS size,i.created_at FROM feature_image i JOIN family f ON f.id=i.feature_id WHERE i.root_id=? ORDER BY i.created_at""",(fid,rid,rid))]
def put(s,rid,fid,name,mime,content,expected_revision,actor="external-client"):
    name=text(name,True,240)
    if mime not in MIMES:raise ValueError("FEATURE_IMAGE_FORMAT")
    try:b=base64.b64decode(content,validate=True)
    except (TypeError,ValueError):raise ValueError("FEATURE_IMAGE_ENCODING")
    magic=(mime=="image/png" and b.startswith(bytes.fromhex("89504e470d0a1a0a"))) or (mime=="image/jpeg" and b.startswith(bytes.fromhex("ffd8ff"))) or (mime=="image/gif" and b[:6] in {b"GIF87a",b"GIF89a"}) or (mime=="image/webp" and b[:4]==b"RIFF" and b[8:12]==b"WEBP")
    if not magic:raise ValueError("FEATURE_IMAGE_FORMAT")
    h=hashlib.sha256(b).hexdigest();c=s.conn;c.execute("BEGIN IMMEDIATE")
    try:
        f=row(c,rid,fid)
        if f["state"]=="MERGED":raise ValueError("FEATURE_MERGED")
        if f["revision"]!=expected_revision:raise ValueError("STALE feature revision")
        old=c.execute("SELECT id FROM feature_image WHERE feature_id=? AND sha256=? AND name=?",(fid,h,name)).fetchone()
        if not old:
            ident=uid();c.execute("INSERT INTO feature_image VALUES(?,?,?,?,?,?,?,?)",(ident,fid,rid,name,mime,h,b,now()))
            rev=f["revision"]+1;c.execute("UPDATE future_feature SET revision=?,updated_at=? WHERE id=?",(rev,now(),fid))
            event(c,rid,fid,"IMAGE_ATTACHED",actor,rev,{"image_id":ident,"name":name,"sha256":h,"size":len(b)})
        c.commit()
        from .future_features import get
        return get(s,rid,fid)
    except BaseException:c.rollback();raise
def read(s,rid,fid,image_id):
    item=next((x for x in metadata(s,rid,fid) if x["id"]==image_id),None)
    if not item:raise ValueError("FEATURE_IMAGE_OUTSIDE_SCOPE")
    b=bytes(s.conn.execute("SELECT content FROM feature_image WHERE root_id=? AND id=?",(rid,image_id)).fetchone()[0])
    if hashlib.sha256(b).hexdigest()!=item["sha256"]:raise ValueError("FEATURE_IMAGE_HASH")
    return {"image":item,"content":base64.b64encode(b).decode("ascii")}
