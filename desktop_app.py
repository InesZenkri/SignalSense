import socket
import threading
import time
import urllib.request
import uvicorn
import webview


class DesktopAPI:

  def save_csv(self):
    window = webview.windows[0]
    file_path = window.create_file_dialog(
        webview.FileDialog.SAVE,
        save_filename="ablauf_protokoll.csv",
        file_types=("CSV Files (*.csv)",),
    )
    if not file_path:
      return {"status": "cancelled"}

    target = file_path[0] if isinstance(file_path, (list, tuple)) else file_path
    csv_data = urllib.request.urlopen("http://127.0.0.1:8000/api/export").read()
    with open(target, "wb") as f:
      f.write(csv_data)
    return {"status": "saved", "path": target}


def start_backend():
  uvicorn.run("main:app", host="127.0.0.1", port=8000, log_level="info")


def wait_for_server(host="127.0.0.1", port=8000, timeout=180.0):
  """Waits until Uvicorn + STUMPY are actually ready."""
  start = time.time()
  while time.time() - start < timeout:
    try:
      with socket.create_connection((host, port), timeout=0.5):
        return True
    except OSError:
      time.sleep(0.3)
  return False


if __name__ == "__main__":
  print("Starting backend (first start can take 1-2 minutes while STUMPY compiles)...")
  server_thread = threading.Thread(target=start_backend, daemon=True)
  server_thread.start()

  if not wait_for_server():
    print("ERROR: Server did not start in time. Check the terminal logs above.")
    raise SystemExit(1)

  api = DesktopAPI()
  webview.create_window(
      title="SignalSense: Batterieproduktion",
      url="http://127.0.0.1:8000",
      width=1280,
      height=820,
      resizable=True,
      js_api=api,
  )
  webview.start()
