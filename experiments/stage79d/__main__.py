import json
from . import collect

print(json.dumps(collect(), sort_keys=True, indent=2))
