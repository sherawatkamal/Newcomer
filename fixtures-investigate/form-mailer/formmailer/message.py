import cgi


def subject(header):
    """The subject given in a header such as 'form-data; subject="Hello"'."""
    _, options = cgi.parse_header(header)
    return options.get("subject", "(none)")
