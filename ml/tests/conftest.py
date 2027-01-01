import sys
from pathlib import Path

import mongomock

sys.path.insert(0, str(Path(__file__).parents[1]))

# mongomock ne connait pas encore l'option "sort" ajoutee par les versions recentes de pymongo
_add_update = mongomock.collection.BulkOperationBuilder.add_update


def _add_update_without_sort(self, *args, sort=None, **kwargs):
    return _add_update(self, *args, **kwargs)


mongomock.collection.BulkOperationBuilder.add_update = _add_update_without_sort
