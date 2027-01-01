"""Guard automatic runs using the exchange calendar and last saved paper session."""
from datetime import datetime, timezone
from pathlib import Path
import json
import sys
from . import data, v5


def due(output, now):
    state = v5.read_state(output)
    if state is None:
        raise RuntimeError('First run requires manual daily initialization')
    expected = data.expected_session(now)
    if state['last_date'] > expected:
        raise ValueError('Checkpoint ahead of exchange calendar')
    if state['last_date'] < expected:
        return True
    health = json.loads((output/'operations.json').read_text())
    return health['mode']=='daily' and health['status']!='completed'


if __name__ == '__main__':
    print('yes' if due(Path(sys.argv[1]), datetime.now(timezone.utc)) else 'no')
