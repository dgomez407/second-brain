"""Common arguments for the installer and standalone stages."""
import argparse


def value(text):
    if not text.strip() or text.startswith("-"):
        raise argparse.ArgumentTypeError("expected a nonempty value, not an option")
    return text


def vault_parser(description, *, required=False):
    parser = argparse.ArgumentParser(description=description, suggest_on_error=True, allow_abbrev=False)
    parser.add_argument("--target", type=value, required=required, default="./brain",
                        help="Target vault directory")
    return parser


def install_args(description, *, setup=False):
    parser = vault_parser(description, required=setup)
    parser.add_argument("--model", type=value, help="Gemini model name")
    parser.add_argument("--gcp-project", type=value, help="Vertex project for new local preferences")
    parser.add_argument("--gcp-location", type=value, help="Vertex region (default us-east4)")
    parser.add_argument("--force", action="store_true", help="Refresh managed templates")
    parser.add_argument("--enable-mcp", action="store_true")
    git = parser.add_mutually_exclusive_group()
    git.add_argument("--no-git", action="store_true")
    if setup:
        git.add_argument("--no-commit", action="store_true")
        git.add_argument("--recover-baseline", action="store_true")
        parser.add_argument("--plan", action="store_true")
        parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if setup and args.json and not args.plan:
        parser.error("--json requires --plan")
    if args.gcp_location and not args.gcp_project:
        parser.error("--gcp-location requires --gcp-project")
    args.gcp_location = args.gcp_location or "us-east4"
    return args
