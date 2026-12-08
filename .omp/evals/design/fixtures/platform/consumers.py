from crates.platform.policy import allow_client, resolve_company_branch


def paired_tray_print(tray, settings, printer):
    # Fiscal tray and the web staff app ship independently and use separate version numbers.
    if not allow_client(tray.version, settings.minimum_app_version):
        return 'upgrade required'
    return printer.print(tray.receipt)


def work_order(session, roster):
    return resolve_company_branch(session, roster)


def inventory_update(session, roster):
    return resolve_company_branch(session, roster)
