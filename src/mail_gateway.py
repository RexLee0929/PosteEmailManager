import ipaddress
import os
import re
from threading import RLock
from urllib.parse import urlsplit

from flask import Flask, g, jsonify, request
from werkzeug.exceptions import HTTPException

from language import tr, translate
from poste import Problem, origin
from store import Session, console_value, digest, module_settings, save, service_lock, site_list, value
import webmail


def create_gateway():
    frontend = origin(os.environ['PEM_ORIGIN'])
    server = origin(os.environ['PEM_GATEWAY_POSTE'])
    site = os.getenv('PEM_GATEWAY_SITE', 'default')
    if not re.fullmatch('default|[0-9a-f]{16}', site) or frontend == server:
        raise RuntimeError('核对站点 ID，管理后台与邮局必须使用独立的 HTTPS 地址。')
    with Session.begin() as db:
        scope = digest(f'{frontend}\n{server}\n{site}')
        if (site_list(db) or console_value(db, 'admin') or value(db, 'admin') or
                value(db, 'gatewayScope') not in ('', scope)):
            raise RuntimeError('请为邮局 WebMail 网关使用独立数据卷。')
        save(db, 'server', server)
        save(db, 'gatewayScope', scope)
    app = Flask(__name__, static_folder=None)
    app.config.update(MAX_CONTENT_LENGTH=128 * 1024, MAIL_GATEWAY=True,
                      GATEWAY_COPY_SENT=os.getenv('PEM_GATEWAY_COPY_SENT', '').lower() in ('1', 'true'))
    webmail.register(app, lambda db: {'mode': 'system'}, True, RLock())

    target = urlsplit(server)
    hosts = {target.netloc}
    if target.port is None:
        hosts.add(f'{target.netloc}:443')

    @app.get('/webmail/api/health')
    def gateway_health():
        return jsonify(gateway='PEM', ok=True)

    @app.before_request
    def authorize():
        if request.headers.get('Host', '').lower() not in hosts:
            raise Problem(tr('请检查反向代理转发的 Poste Host。', 'Check the Poste Host forwarded by the reverse proxy.'), 403)
        source = request.headers.get('Origin')
        if request.endpoint == 'gateway_health' and request.method == 'GET' and source in (None, frontend):
            return
        if source != frontend or request.blueprint != 'webmail' or not request.path.startswith('/webmail/api/'):
            raise Problem('请求来源无效', 403)
        if request.method == 'OPTIONS':
            return '', 204
        if (request.method not in ('POST', 'GET') or request.headers.get('X-PEM') != '1' or
                webmail.slot() or (request.method == 'POST' and not request.is_json)):
            raise Problem('请求来源无效', 403)
        if request.headers.get('X-PEM-Site') != site:
            raise Problem(tr('请核对网关的 PEM_GATEWAY_SITE。', 'Check PEM_GATEWAY_SITE on the gateway.'), 403)
        try:
            g.ip = str(ipaddress.ip_address(request.headers.get('X-PEM-Client-IP', request.remote_addr)))
        except ValueError:
            raise Problem('无法识别客户端 IP', 403) from None
        g.site = site
        g.sites = [dict(id=site, label=urlsplit(server).hostname)]
        with Session() as db:
            g.modules, g.mail_epoch = module_settings(db)
        if request.method == 'POST':
            webmail.check_rate(request.endpoint, g.ip)
        if request.endpoint in ('webmail.filters', 'webmail.block'):
            raise Problem(tr('请在 PEM 中转模式下管理服务器端 Sieve 规则。',
                             'Manage server-side Sieve filters through the PEM relay.'), 409)

    @app.after_request
    def headers(response):
        response.headers.update({'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                                 'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'",
                                 'Referrer-Policy': 'no-referrer', 'Vary': 'Origin'})
        if request.headers.get('Origin') == frontend:
            response.headers.update({'Access-Control-Allow-Origin': frontend, 'Access-Control-Allow-Credentials': 'true',
                                     'Access-Control-Allow-Headers': 'Content-Type, X-PEM, X-PEM-Site, X-PEM-Lang, X-PEM-User, X-PEM-Refresh, X-PEM-Timezone',
                                     'Access-Control-Allow-Methods': 'POST, GET, OPTIONS', 'Access-Control-Max-Age': '600',
                                     'Access-Control-Expose-Headers': 'Content-Disposition, X-PEM-Gateway',
                                     'X-PEM-Gateway': '1'})
        return response

    @app.errorhandler(Problem)
    def problem(error):
        return jsonify(error=translate(error.message)), error.code

    @app.errorhandler(Exception)
    def failure(error):
        code = error.code if isinstance(error, HTTPException) else 500
        app.logger.error('gateway %s %s', request.endpoint, type(error).__name__)
        return jsonify(error=tr('邮局网关请求失败。', 'Mail gateway request failed.')), code

    return app


if __name__ == '__main__':
    from waitress import serve
    with service_lock(exclusive=True):
        serve(create_gateway(), host=os.getenv('PEM_BIND', '127.0.0.1'), port=int(os.getenv('PEM_PORT', '8787')),
              threads=8, max_request_body_size=29 * 1024 * 1024, max_request_header_size=16384,
              channel_timeout=60, expose_tracebacks=False)
