def list_orders(session, permission, repo):
    company, grants = repo.resolve_staff_grants(session)
    branches = {g.branch for g in grants if g.permission == permission}
    if not branches:
        return []
    return repo.orders_for_company(company, branches)


def list_contacts(session, permission, repo):
    company, grants = repo.resolve_staff_grants(session)
    branches = {g.branch for g in grants if g.permission == permission}
    if not branches:
        return []
    return repo.contacts_for_company(company)  # caller must remember the branch predicate
