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
6. After local cleanup, attempt to unsubscribe only the project's webhook URL
   in MAX. Allow up to five seconds for the remote call. If the token is missing,
   unreadable or rejected, or MAX does not confirm removal, log
   `project_delete.max_unsubscribe_unconfirmed` without credentials. Recheck
   ownership and finish SQL deletion, including the saved integration. This
   applies to permanent deletion of both Cell and legacy projects. A database,
   ownership or storage failure still prevents completion.

An unconfirmed subscription may remain in MAX. If necessary the bot owner can
remove that specific old URL in MAX. Other subscriptions may serve other
projects. Normal disconnect and token rotation retain their confirmation rules.
Never report an unconfirmed unsubscribe as successful or delete SQL rows by hand.

## Private model responses

The SQL transaction that removes the project also marks its provider attempts
with `project_deleted_at`. A rollback cancels both changes. Missing projects
alone never authorize cleanup. The migration leaves historical attempts
unmarked. For a previously deleted project, first match its exact ID to a
confirmed deletion request and storage receipt. Verify its absence, review
the immutable attempt inventory, and mark only that reviewed set in one
transaction. Never infer deletion from age or mark all missing projects.

With response retention enabled, the gateway checks explicit deletions even
when periodic expiry for live projects is off. It waits for the configured
retention period (seven days in production), longer recorded deadlines,
completed reconciliation, matching financial receipts and absence of both
the project and run. A hold or an uncertain storage result keeps the quota
reserved. Successful cleanup frees the private body and chunk storage while
retaining accounting and dispatch evidence.

Use an unversioned private response bucket. Verify this before rollout and
check the version-inclusive listing for the affected attempt prefixes after
cleanup. A missing current object cannot prove erasure of earlier versions.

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
