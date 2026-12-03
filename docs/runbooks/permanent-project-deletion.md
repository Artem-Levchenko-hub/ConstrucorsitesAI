# Permanent deletion of MAX Cell projects

Use the normal owner deletion action. A committed deletion request blocks new
work. The API worker owns retries. Hibernation, unpublishing and restoring a
version must never invoke permanent deletion.

## What the worker does

1. Claim the existing request and finish the fenced Cell destroy. The last
   checkpoint can temporarily increase disk use. It remains available while
   the outcome of stopping the runtime is uncertain.
2. Retire legacy serving resources. The bound Cell controller also retires
   its own publication before removing local data.
3. Persist the project, owner, workspace, controller and epoch before physical
   cleanup. The owner controller checks the deletion fence and terminal destroy,
   refuses active consumers and records a manifest. Only matching local volumes
   and workspace paths are eligible. An interrupted attempt can resume against
   the remaining subset. Auxiliary workspaces need their own completed destroy.
4. Remove retired publication claims with matching ownership and Kubernetes
   preconditions. Keep the disabled identity. Verify the backing storage
   separately when the storage class retains released volumes.
5. Remove the exact repository object, project checkpoints, snapshot previews,
   reference uploads and generated media, including object versions. Never
   sweep shared buckets by age.
6. Confirm MAX webhook removal and finalize SQL deletion. A rejected bot token
   can leave a hidden project pending even after local storage is reclaimed.
   Resolve the same bot's connection and let the worker retry. Never manufacture
   a successful unsubscribe or remove the pending row by hand.

Account balances, financial history, deletion barriers, minimal operational
receipts and independent backups survive. Legacy shared PostgreSQL schema
archives follow their own retention policy. Do not identify a schema for
destructive cleanup by a shortened UUID alone.

## Backfill for projects deleted before physical cleanup existed

Reconcile the complete platform census, both controllers, actual publication
cluster and the current production smoke target. Match the historical deletion
inventory by full IDs. Exclude live, ambiguous or newly created projects.
Check backup and restore evidence, competing operations and free space first.
Use the deployed controller environment and its normal service account.

* For an orphaned publication, first prove the project, source workspace,
  owner and slug, then use the publication service's normal disable operation.
  Follow the smoke rotation procedure before retiring a monitored publication.
* Call `project_purge.purge_deleted_workspace(root, workspace_id, project_id)`
  for a dry run on the owning controller. Review refusals individually. Resolve
  stale consumers using their exact identities. Do not force removal.
* Recheck the census and call the same function with `apply=True` and the
  reviewed `expected_digest`. Complete publication cleanup with
  `purge_retired_claims(project_id, workspace_id, apply=True)` on that controller.
  For an uncertain result inspect the fence, receipt and actual remaining
  resources before resuming. Do not replay the original admission.
* For objects whose SQL project is already gone, match the full project UUID
  against the deletion inventory and current census before using
  `repo.delete_repo(project_id)` through Core maintenance. Keep shared media
  namespaces, task attachments and backup buckets outside the sweep.
* Verify project volumes, files, claims, object listings, ingress, health and
  the remaining SQL obligations. Run normal build and registry retention.
  Report actual filesystem free-byte changes separately from logical file sizes.

Never run a host-wide prune. A missing or mismatched proof, an active mount or
an unconfirmed external effect is a reason to investigate that individual item.
