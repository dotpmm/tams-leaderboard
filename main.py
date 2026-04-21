from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from typing import List

app = FastAPI()

# Shared state (your "leaderboard value")
current_score = 0

# Store connected clients
clients: List[WebSocket] = []


# 🔌 WebSocket endpoint
@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    clients.append(websocket)

    # Send current value immediately on connect
    await websocket.send_json({"score": current_score})

    try:
        while True:
            await websocket.receive_text()  # keep connection alive
    except WebSocketDisconnect:
        clients.remove(websocket)


# 📡 Broadcast function
async def broadcast():
    for client in clients:
        await client.send_json({"score": current_score})


# 🔥 Update endpoint
@app.get("/update")
async def update_score():
    global current_score
    current_score += 10  # increment (you can customize this)

    await broadcast()

    return {"message": "Score updated", "score": current_score}


# 📺 Dashboard UI
@app.get("/dashboard")
async def dashboard():
    html_content = """
    <!DOCTYPE html>
    <html>
    <head>
        <title>Live Dashboard</title>
        <style>
            body {
                margin: 0;
                height: 100vh;
                display: flex;
                justify-content: center;
                align-items: center;
                background: black;
                color: white;
                font-size: 80px;
                font-family: Arial, sans-serif;
            }
        </style>
    </head>
    <body>
        <div id="score">0</div>

        <script>
            const scoreEl = document.getElementById("score");

            const ws = new WebSocket("ws://" + location.host + "/ws");

            ws.onmessage = (event) => {
                const data = JSON.parse(event.data);
                scoreEl.textContent = data.score;
            };

            ws.onclose = () => {
                setTimeout(() => location.reload(), 2000);
            };

            // Optional: click to fullscreen
            document.body.addEventListener("click", () => {
                if (document.documentElement.requestFullscreen) {
                    document.documentElement.requestFullscreen();
                }
            });
        </script>
    </body>
    </html>
    """
    return HTMLResponse(html_content)