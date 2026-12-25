"""Pure dependency scheduling shared by the production kernel and coordinator."""
from collections import deque


def order(dependencies):
    """Stable topological order; reject unknown producers, duplicate edges and cycles."""
    keys=list(dependencies); rank={k:i for i,k in enumerate(keys)}
    children={k:[] for k in keys}; counts={}
    for k,deps in dependencies.items():
        deps=list(deps)
        if len(set(deps))!=len(deps): raise ValueError(f'Duplicate dependency: {k}')
        if any(x not in rank for x in deps): raise ValueError(f'Unknown dependency of {k}')
        counts[k]=len(deps)
        for x in deps: children[x].append(k)
    import heapq
    ready=[(rank[k],k) for k in keys if counts[k]==0];heapq.heapify(ready);result=[]
    while ready:
        _,k=heapq.heappop(ready);result.append(k)
        for child in children[k]:
            counts[child]-=1
            if counts[child]==0:heapq.heappush(ready,(rank[child],child))
    if len(result)!=len(keys):raise ValueError('Dependency cycle: '+', '.join(k for k in keys if counts[k]))
    return result


def descendants(dependencies, seeds):
    order(dependencies)
    children={k:[] for k in dependencies}
    for k,deps in dependencies.items():
        for d in deps:children[d].append(k)
    seen=set(seeds);q=deque(seen)
    while q:
        for k in children.get(q.popleft(),()):
            if k not in seen:seen.add(k);q.append(k)
    return seen


def ready_tasks(dependencies, completed):
    order(dependencies); done=set(completed)
    if not done<=set(dependencies):raise ValueError('Unknown completed task')
    for k in done:
        if not set(dependencies[k])<=done:raise ValueError(f'Completed task has unresolved dependencies: {k}')
    return [k for k,v in dependencies.items() if k not in done and set(v)<=done]
