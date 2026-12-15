"""Owner-local presentation preference. No project or authorization changes."""
import json,os,tempfile
from pathlib import Path
LANGUAGES={"en","he","ru"}
def path(db):return Path(db).resolve().with_name(Path(db).name+".ui-preferences.json")
def language(db):
    try:
        value=json.loads(path(db).read_text(encoding="utf-8-sig")).get("language")
        return value if value in LANGUAGES else "en"
    except (OSError,ValueError,TypeError,AttributeError):return "en"
def set_language(db,value):
    if value not in LANGUAGES:raise ValueError("INVALID_LANGUAGE")
    p=path(db);p.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".yakindex-ui-",dir=p.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as stream:
            json.dump({"language":value},stream);stream.flush();os.fsync(stream.fileno())
        os.replace(tmp,p)
    finally:Path(tmp).unlink(missing_ok=True)
    return {"language":value}
def dictionaries():
    p=Path(__file__).resolve().with_name("native-i18n.json")
    try:return json.loads(p.read_text(encoding="utf-8"))
    except (OSError,ValueError):return {}
def translate(db,key):
    data=dictionaries();return data.get(language(db),{}).get(key) or data.get("en",{}).get(key) or key
