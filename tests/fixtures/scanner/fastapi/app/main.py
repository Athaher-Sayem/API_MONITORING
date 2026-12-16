from fastapi import APIRouter, Depends, FastAPI

app = FastAPI(title="Items API")
router = APIRouter(prefix="/items", tags=["items"])


@router.get("")
async def list_items():
    return []


@router.get("/{item_id}")
async def get_item(item_id: int, user=Depends(get_current_user)):
    return {"id": item_id}


@router.post("", status_code=201)
async def create_item(payload: dict):
    return payload


app.include_router(router, prefix="/api/v1")
