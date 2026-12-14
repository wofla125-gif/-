"""Open the local app only after this server has actually bound successfully."""
import argparse,threading,webbrowser
import uvicorn


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--open-browser',action='store_true')
    args=parser.parse_args()
    if not 1024<=args.port<=65535:parser.error('port must be 1024..65535')
    server=uvicorn.Server(uvicorn.Config('app.main:create_app',factory=True,host='127.0.0.1',port=args.port,access_log=False))
    finished=threading.Event()
    if args.open_browser:
        def open_when_started():
            while not finished.wait(.1):
                if server.started:
                    webbrowser.open(f'http://127.0.0.1:{args.port}/');return
        threading.Thread(target=open_when_started,daemon=True).start()
    try:server.run()
    finally:finished.set()


if __name__=='__main__':main()
