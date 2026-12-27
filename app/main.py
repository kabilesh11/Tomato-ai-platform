"""All services in one process, for a single live deployment."""
import asyncio
from contextlib import asynccontextmanager
from . import worker, control, agent
from .gateway import app, lifespan

@asynccontextmanager
async def all_in_one(a):
    async with lifespan(a):
        task = asyncio.create_task(worker.loop())
        yield
        task.cancel()

app.router.lifespan_context = all_in_one
for r in (control.ui, control.api, agent.router): app.include_router(r)
