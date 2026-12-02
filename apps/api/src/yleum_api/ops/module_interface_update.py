"""Use the Core maintenance launcher to prepare or apply one project update."""

import argparse
import asyncio
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker

from yleum_api.core.db import dispose_engine, get_engine
from yleum_api.services import restorations
from yleum_api.services.max_module_update import (
    apply_module_update,
    owned_update,
    prepare_module_update,
)
from yleum_api.services.restoration_runtime import HttpRestorationRuntime


async def run(args: argparse.Namespace) -> None:
    try:
        async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
            if args.action == "prepare":
                result = await prepare_module_update(
                    session, args.project, args.owner, args.snapshot, HttpRestorationRuntime(),
                )
            elif args.action == "apply":
                result = await apply_module_update(
                    session, args.project, args.owner, args.operation, args.snapshot,
                    args.report_revision, HttpRestorationRuntime(),
                )
            elif args.action == "cancel":
                await owned_update(session, args.project, args.owner, args.operation)
                result = await restorations.cancel_restoration(
                    session, args.project, args.owner, args.operation, HttpRestorationRuntime(),
                )
            else:
                await owned_update(session, args.project, args.owner, args.operation)
                result = await restorations.get_restoration(
                    session, args.project, args.owner, args.operation,
                )
            print(result.model_dump_json(exclude={"applied_snapshot"}))
    finally:
        await dispose_engine()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("prepare", "status", "apply", "cancel"):
        command = commands.add_parser(action)
        command.add_argument("project", type=UUID)
        command.add_argument("owner", type=UUID)
        if action in {"prepare", "apply"}:
            command.add_argument("snapshot", type=UUID)
        if action in {"status", "apply", "cancel"}:
            command.add_argument("operation", type=UUID)
        if action == "apply":
            command.add_argument("report_revision", type=int)
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
