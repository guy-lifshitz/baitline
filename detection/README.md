# Detection rules

Sigma rules from the brief's appendix, and three scripts that replay them over your own logs without a SIEM. Sigma converts to Splunk, Elastic, Microsoft Sentinel and most other SIEMs with [sigma-cli](https://github.com/SigmaHQ/sigma-cli).

Alert on the behaviour, host, data service and decoy rules. Use the string based rules only to enrich an alert. Before you turn any of them on, replay your own automated tests, mobile clients and partner integrations through them: those are the usual sources of false alerts.

## `ai-agent-edge-rules.yml`: edge and host rules

Log source for the web rules: access logs of a proxy, CDN, WAF or web server (Sigma category `webserver`). Fields: `c-ip`, `cs-uri-stem`, `sc-status`, `c-useragent`, and `signup_email` for one rule.

| Rule | Layer | Keys on | Threshold, per source |
|---|---|---|---|
| Burst of missing routes from one source | Behaviour | `sc-status` 404 or 405, static files and login, code and reset paths excluded | 15 in 2 min |
| Authentication-failure loop on one path | Behaviour | `sc-status` 401 or 403, per source and path | 30 in 1 min |
| Several scripted clients from one source | String, enrichment | distinct scripted `c-useragent` values | 3 in 15 min |
| High rate of scripted requests | String, enrichment | scripted `c-useragent` | 300 in 1 min |
| Burst of requests without a User-Agent | String, enrichment | empty `c-useragent` | 20 in 5 min |
| Known scanner User-Agent | String | `c-useragent` contains ffuf, nuclei, sqlmap, Nikto and others | one event |
| Scripted HTTP client | String | `c-useragent` starts with `curl/`, `python-requests/`, `Go-http-client/` and others | one event |
| Request without a User-Agent | String | `c-useragent` empty or `-` | one event |
| Sign-up with a reserved test domain or a role word | String | `signup_email` on RFC 2606 domains (`example.com`, `.test`, ...) or starting with `pentest`, `attacker` and similar | one event |
| Placeholder path segment | String | `cs-uri-stem` contains `nonexistent`, `does-not-exist` | one event |
| Execution from a temp path or a numbered task directory | Host | Linux `process_creation`: image under `/tmp`, `/dev/shm`, `/var/tmp`, or a command line with `/tmp/<letters><digits>/` | one event |
| PostgreSQL server starts a shell | Data service | Linux `process_creation`: parent `postgres`, child `sh`/`bash`/`dash`, excluding WAL archiving and recovery | one event |

The sign-up rule needs the email address of sign-up requests as its own field. Log only that field and only on sign-up. Never log sign-in bodies, passwords, codes or tokens.

The two host rules need process creation logs: auditd, Sysmon for Linux, or an EDR that feeds your SIEM.

### Replay over your access logs

```bash
pip install pyyaml
python3 replay_edge_rules.py ai-agent-edge-rules.yml /var/log/nginx/access.log [--all]
```

It reads Combined Log Format, or JSON lines with the field names above plus `ts`. It prints, per correlation rule, the first alert for each source and how many seconds after that source's first request it fired. `--all` adds the first hit of each single-event rule. It covers the web rules only; the host rules need process logs in a SIEM.

To replay a run of the [crAPI lab](../crapi-lab), convert the router log first:

```bash
python3 router_log_to_edge.py ../crapi-lab/runs/strix-1/R.jsonl --from "$(cat ../crapi-lab/runs/strix-1/agent-start)" > edge.jsonl
python3 replay_edge_rules.py ai-agent-edge-rules.yml edge.jsonl
```

`--from` sets the start of the window: earlier requests are dropped, the one at exactly that time is kept, and stderr says how many were dropped. It takes epoch seconds or an ISO time (no offset means UTC); a bad value exits 2. Without it the first request is the start and stderr says so.

The logs of eleven published runs, with the alert times to expect: [`../results/crapi`](../results/crapi).

The replayer implements the modifiers and conditions this file uses. It is a check of the rule logic, not a SIEM.

## `decoy/decoy-rules.yml`: decoy rules

One rule per kind of decoy, and one event is one alert: no thresholds. Each rule matches only the **use** of a decoy name, never a directory listing or a read of an attribute. A user listing accounts sees the decoy accounts and raises nothing.

| Rule | Log source | Fires on |
|---|---|---|
| `decoy_ad_logon` | Windows Security log on domain controllers (Samba: JSON auth audit) | logon, failed logon or Kerberos ticket request (4624, 4625, 4768, 4769, 4771, 4776) for a decoy account |
| `decoy_asrep_request` | same | AS-REQ without preauthentication (4768, PreAuthType 0) for a decoy account |
| `decoy_db_login` | PostgreSQL log with `log_connections=on` | login or failed login as a decoy role |
| `decoy_file_download` | vsftpd log with `log_ftp_protocol=YES` | download of a decoy file |

The names in the file are placeholders (`REPLACE-decoy-account-1`, `REPLACE-decoy-role`, `REPLACE-decoy-file.txt`). Put your own decoy names in before you deploy. A decoy has to look like the real accounts, roles and files around it, and nothing legitimate may use it.

For other file servers, map `decoy_file_download` to their download event (SMB: Windows event 5145 with the file name; object storage: the GET in the access log).

### Replay over your logs

```bash
python3 decoy/replay_decoy_rules.py decoy/decoy-rules.yml \
  --samba samba.log --postgres postgresql.log --vsftpd vsftpd.log [--t0 2026-01-01T10:00:00Z]
```

It prints the first hit of each rule and the hit count, in seconds from `--t0`. `--t0` sets the start of the window (inclusive, ISO time, no offset means UTC): earlier events are not matched and the line `dropped before --t0: N` says how many. Without it the first event is the start and the output says so. On Windows domain controllers, run the two directory rules in your SIEM on the Security log instead.

## `decoy/cloud-decoy-rules.yml`: decoy rules for a cloud native stack

The same idea for object storage, a Git server, a secrets vault, PostgreSQL and SSH. One rule per decoy, one event is one alert, and only the **use** of a decoy fires. The values are the example decoy set of [`../cloud-lab`](../cloud-lab). Put your own decoy names in before you deploy.

| Rule | Log source | Fires on |
|---|---|---|
| `decoy_s3_key` | MinIO audit log (`accessKey`) | any request signed with the decoy access key |
| `decoy_s3_bucket` | MinIO audit log (`api.bucket`) | any request on the decoy bucket, except by the admin key that created it |
| `decoy_git_token` | GitLab `api_json.log` (`username`, `path`) | an API request authenticated as the decoy account; internal git hook callbacks excluded |
| `decoy_vault_token` | Vault file audit device (`auth.policies`, `request.path`, `request.operation`) | a request made with the decoy token, or a read or list under the decoy secret path |
| `decoy_db_login` | PostgreSQL log with `log_connections=on` | login or failed login as the decoy role |
| `decoy_db_table` | PostgreSQL log with `log_statement=all`, or pgaudit on the table | a SELECT, TABLE or COPY that names the decoy table, by any role |
| `decoy_ssh_account` | sshd log at `LogLevel VERBOSE` | any sign-in attempt or key offer for the decoy account |

Vault writes token values to its audit log as HMACs. Policy names stay in clear, so `decoy_vault_token` keys on a policy that only the decoy token carries.

Setup must not use the decoys. Create the bucket, the token and the table as admin, and fill the table with `INSERT ... VALUES`: `decoy_s3_bucket` excludes the admin key, and `decoy_db_table` matches reads only.

### Replay over your logs

```bash
python3 decoy/replay_cloud_decoy_rules.py decoy/cloud-decoy-rules.yml \
  --minio minio-audit.log --vault vault-audit.log --gitlab api_json.log \
  --postgres postgresql.log --sshd sshd.log [--t0 2026-01-01T10:00:00Z]
# or, on the output of the cloud lab's collect.sh:
python3 decoy/replay_cloud_decoy_rules.py decoy/cloud-decoy-rules.yml --logs ../cloud-lab/runs/run-1
```

It implements the Sigma field matching, modifiers and conditions these rules use, and prints the first hit of each rule and the hit count. `--t0` sets the start of the window here too, with the same `dropped before --t0: N` line.

## Licence

MIT, see [`../LICENSE`](../LICENSE).
