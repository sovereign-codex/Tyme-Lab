"""Serve the non-authorizing CMS compatibility route independently of the runtime."""

from fastapi import APIRouter, FastAPI
from pydantic import BaseModel, StrictStr

from backend import cms_bindings


router = APIRouter()


class CMSPayload(BaseModel):
    text: StrictStr


@router.post("/cms/execute")
async def cms_execute(payload: CMSPayload):
    """Return the interpreter's classification without executing a command."""
    result = cms_bindings.execute(payload.text)
    parsed_fields = ("ns", "name", "action", "args", "origin", "raw")
    return {
        "mode": result.mode,
        "canonical": result.canonical,
        "parsed": (
            {name: getattr(result.parsed, name, None) for name in parsed_fields}
            if result.parsed else None
        ),
        "result": result.result,
        "error": result.error,
        "notes": result.notes or {},
    }


app = FastAPI(title="TYME CMS local compatibility")
app.include_router(router)
