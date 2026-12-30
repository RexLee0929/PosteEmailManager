VERSION = '1.0.1 Dev'
WEBMAIL_VERSION = '1.0.0'
COLLECTOR_VERSION = '1.0.0'
COMPONENT_VERSIONS = {'pem': VERSION, 'webmail': WEBMAIL_VERSION, 'collector': COLLECTOR_VERSION}
IMAGE = 'rexlee929/posteemailmanager:' + ('dev' if VERSION.endswith(' Dev') else VERSION)
