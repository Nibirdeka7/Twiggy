import asyncio
import selectors

import uvicorn


if __name__ == "__main__":
    loop = asyncio.SelectorEventLoop(selectors.SelectSelector())

    asyncio.set_event_loop(loop)

    config = uvicorn.Config(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        loop="asyncio",
    )

    server = uvicorn.Server(config)
    loop.run_until_complete(server.serve())