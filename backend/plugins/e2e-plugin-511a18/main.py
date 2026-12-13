from ypt_plugin import Plugin, text

app = Plugin(name='E2E 插件')

@app.on_command('/ping')
def ping(msg, ctx):
    return text('pong-from-plugin')

@app.on_command('/e2e')
def e2e(msg, ctx):
    return text('插件收到：' + msg.args_after('/e2e'))

if __name__ == '__main__':
    app.run()
