PARENT_GRANTS = {
    'order': ('orders:read', 'orders:write', 'orders:work'),
    'purchase': ('purchases:read', 'purchases:write', None),
    'deposit': ('deposits:read', 'deposits:write', None),
}


def allow(staff_id, scoped_grants, file, action):
    read, write, work = PARENT_GRANTS[file.parent_kind]
    branch_grants = scoped_grants.get(file.parent_branch, set())
    if action == 'view':
        return read in branch_grants
    return write in branch_grants or (work in branch_grants and file.uploader == staff_id)
