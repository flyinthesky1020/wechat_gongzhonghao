from flask import Flask

app = Flask(__name__)

@app.route('/')
def index():
    return '<h1>微信公众号文章导出工具 - 正在建设中</h1>'

if __name__ == '__main__':
    app.run(debug=True, host='127.0.0.1', port=5000, threaded=True)
