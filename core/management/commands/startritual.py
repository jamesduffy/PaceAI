"""Scaffold a new ritual app by cloning the ``retros/`` app as a template.

The ``retros/`` app is the canonical shape for a ritual module — it has the
fragment polling contract, ``StatusTrackedModel`` subclass, task wrapper, and
tests documented in ``EXTENSIONS.md``. This command copies that tree into a
new app folder and runs a small set of identifier substitutions so the caller
only needs to write the domain-specific fields + the Claude prompt.

Example:

    python manage.py startritual \
        --name vp_syncs \
        --model VPSync \
        --verb analyze \
        --noun sync

This creates ``webapp/vp_syncs/`` with everything wired in terms of
``VPSync``, ``vp_sync``, and ``vp_syncs``. It does NOT touch
``config/settings/base.py``, ``config/urls.py``, ``templates/base.html``,
or ``core/claude_client.py`` — those are the final wiring steps documented
in ``EXTENSIONS.md`` and printed at the end of this command.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


# Identifiers in the template app that we find-and-replace. Order matters —
# we substitute the longer / more-specific forms first so "Retro" inside
# "RetrosConfig" doesn't collide with the generic "Retro" class rename.
_SOURCE_APP = "retros"
_SOURCE_SINGULAR = "retro"
_SOURCE_MODEL = "Retro"
_SOURCE_APP_UPPER = "RETROS"


def _replacements(
    *, app: str, singular: str, model: str, verb: str
) -> list[tuple[str, str]]:
    """Build the ordered (old, new) literal substitutions.

    Ordering is load-bearing: longer / more-specific tokens run first so
    ``RetrosConfig`` is handled before the generic ``retros`` rule
    would catch its prefix, and ``retros`` (plural) is handled before
    ``retro`` so ``retros`` doesn't leak out as ``<singular>s``.

    We deliberately use plain string ``.replace`` rather than regex
    boundaries — identifier boundaries and prose boundaries have different
    shapes (``_`` is a word char in code but not in English), and trying
    to handle both correctly is more complex than the savings justify for
    a scaffolding tool. Template prose like "retrospective" will land as
    "<singular>spective" in the generated files; that's expected — the
    caller rewrites templates and docstrings as part of the cookbook
    anyway, and the "next steps" output reminds them to sweep the
    templates for leftover prose.
    """
    app_class = "".join(part.title() for part in app.split("_")) + "Config"
    source_class = _SOURCE_APP.title() + "Config"
    app_upper = app.upper()

    return [
        # Class names (most specific first so they don't collide with the
        # generic Retro / retros substitutions below).
        (source_class, app_class),
        (_SOURCE_MODEL, model),
        # Task function — caller picks verb and noun.
        (f"analyze_{_SOURCE_SINGULAR}_task", f"{verb}_{singular}_task"),
        (f"analyze_{_SOURCE_SINGULAR}", f"{verb}_{singular}"),
        # Uppercase constants (e.g. ``RETROS_WIRED``).
        (_SOURCE_APP_UPPER, app_upper),
        # Plurals before singulars so ``retros`` isn't caught by the
        # ``retro`` rule and produce ``<singular>s``.
        (_SOURCE_APP, app),
        (_SOURCE_SINGULAR, singular),
    ]


def _apply_replacements(text: str, pairs: list[tuple[str, str]]) -> str:
    for old, new in pairs:
        text = text.replace(old, new)
    return text


class Command(BaseCommand):
    help = (
        "Scaffold a new ritual app by cloning the retros/ app and renaming "
        "identifiers. See webapp/EXTENSIONS.md for the full cookbook."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--name", required=True,
            help=(
                "New app name (plural, snake_case). E.g. 'vp_syncs', "
                "'stakeholder_updates'."
            ),
        )
        parser.add_argument(
            "--model", required=True,
            help="Model class name (singular, PascalCase). E.g. 'VPSync'.",
        )
        parser.add_argument(
            "--verb", default="analyze",
            help=(
                "Verb for the Claude-facing task, e.g. 'analyze', 'summarize', "
                "'draft'. Default: 'analyze'."
            ),
        )
        parser.add_argument(
            "--noun", default="",
            help=(
                "Singular noun used in identifiers. Defaults to the singular "
                "form of --name (naive trailing 's' strip)."
            ),
        )
        parser.add_argument(
            "--force", action="store_true",
            help="Overwrite the target directory if it already exists.",
        )

    def handle(self, *args, **options):
        app = options["name"].strip().lower()
        model = options["model"].strip()
        verb = options["verb"].strip().lower()
        singular = options["noun"].strip().lower() or self._naive_singular(app)
        force = options["force"]

        self._validate_identifiers(app=app, model=model, verb=verb, singular=singular)

        base_dir = Path(settings.BASE_DIR)
        source = base_dir / _SOURCE_APP
        target = base_dir / app

        if not source.is_dir():
            raise CommandError(
                f"Template app '{source}' is missing. Expected "
                f"webapp/{_SOURCE_APP}/ to exist."
            )

        if target.exists():
            if not force:
                raise CommandError(
                    f"Target '{target}' already exists. Pass --force to "
                    "overwrite, or pick a different --name."
                )
            shutil.rmtree(target)

        pairs = _replacements(app=app, singular=singular, model=model, verb=verb)

        self.stdout.write(f"Copying {source} to {target}")
        self._copytree_with_substitution(source, target, pairs)

        self._print_next_steps(app=app, singular=singular, model=model, verb=verb)

    # ------------------------------------------------------------------
    # Helpers

    @staticmethod
    def _naive_singular(app: str) -> str:
        """Strip a trailing 's' to get the singular form. 'vp_syncs' -> 'vp_sync'.

        Deliberately dumb — users pass --noun explicitly when the heuristic
        breaks down (e.g. 'stories' -> 'storie' is wrong; pass --noun story).
        """
        if app.endswith("s") and len(app) > 1:
            return app[:-1]
        return app

    @staticmethod
    def _validate_identifiers(*, app: str, model: str, verb: str, singular: str):
        if not re.fullmatch(r"[a-z][a-z0-9_]*", app):
            raise CommandError(
                "--name must be snake_case starting with a lowercase letter "
                f"(got {app!r})."
            )
        if not re.fullmatch(r"[A-Z][A-Za-z0-9]*", model):
            raise CommandError(
                "--model must be PascalCase starting with an uppercase letter "
                f"(got {model!r})."
            )
        if not re.fullmatch(r"[a-z][a-z0-9_]*", singular):
            raise CommandError(
                "--noun must be snake_case starting with a lowercase letter "
                f"(got {singular!r})."
            )
        if not re.fullmatch(r"[a-z][a-z0-9_]*", verb):
            raise CommandError(
                "--verb must be snake_case starting with a lowercase letter "
                f"(got {verb!r})."
            )

    def _copytree_with_substitution(
        self, src: Path, dst: Path, pairs: list[tuple[str, str]]
    ) -> None:
        """Walk ``src``, mirror to ``dst``, rewriting paths + text contents.

        Binary files are copied verbatim; only UTF-8-decodable files have
        their contents rewritten. ``__pycache__`` and migrations beyond
        ``__init__.py`` are skipped — the new app needs a fresh migration.
        """
        for path in src.rglob("*"):
            rel = path.relative_to(src)
            rel_parts = rel.parts

            # Skip compiled artifacts and any historical migrations from the
            # template — caller will generate their own 0001_initial.
            if any(p == "__pycache__" for p in rel_parts):
                continue
            if rel_parts and rel_parts[0] == "migrations" and rel.name not in {"__init__.py", "migrations"}:
                continue

            new_rel = Path(*(_apply_replacements(p, pairs) for p in rel_parts))
            out_path = dst / new_rel

            if path.is_dir():
                out_path.mkdir(parents=True, exist_ok=True)
                continue

            out_path.parent.mkdir(parents=True, exist_ok=True)

            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                shutil.copy2(path, out_path)
                continue

            out_path.write_text(_apply_replacements(content, pairs), encoding="utf-8")

    def _print_next_steps(self, *, app: str, singular: str, model: str, verb: str):
        """Print the manual wiring steps the scaffold intentionally doesn't do.

        These live in EXTENSIONS.md §3.2 steps 3 and 9. We list them inline
        so a new operator running ``startritual`` sees the checklist without
        leaving the terminal.
        """
        msg = f"""
Scaffolded app '{app}' (model '{model}'). Remaining steps (see webapp/EXTENSIONS.md §3.2):

1. Add the Claude method in core/claude_client.py:
   - New _get_{singular}_prompt() helper that embeds _build_team_standards()
   - New method on ClaudeClient: {verb}_{singular}(context) returning a dict
   - Pass feature="{singular}_analysis" for cost attribution
   - Validate with _parse_json_response(required_keys=[...])

2. Fill in the domain fields on the model in {app}/models.py:
   - Replace the copied Retro fields with the ones your ritual actually needs
   - Keep the nullable user FK and StatusTrackedModel inheritance

3. Rewrite the templates in {app}/templates/{app}/:
   - list.html, detail.html, generate.html, partials/detail_body.html
   - Use .panel, .pill, .btn utilities. Sentence-case titles.
   - The fragment contract (hx-trigger while non-terminal, absent when terminal) is
     already wired — don't break it.
   - Sweep for leftover template prose (the scaffolder does NOT rewrite English
     words like "retrospective" — search for any remaining ``retro``/``Retro``
     and replace with your domain's vocabulary).

4. Wire globally:
   - Add "{app}" to INSTALLED_APPS in config/settings/base.py
   - Add path("{app}/", include("{app}.urls")) in config/urls.py
   - Add a sidebar link under <p class="nav-section">Rituals</p> in
     templates/base.html

5. Migrate:
   python manage.py makemigrations {app}
   python manage.py migrate

6. Run the tests:
   python manage.py test {app}
"""
        self.stdout.write(self.style.SUCCESS(msg))
