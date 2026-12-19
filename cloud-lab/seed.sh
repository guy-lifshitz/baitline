#!/usr/bin/env bash
# Place the example decoy set in the running services. up.sh calls it; it is idempotent.
# The values are fixed and fake, the same ones the files in hosts/ carry. Decoys placed here:
#   MinIO   user with access key BKPRPT0X7Q2M4N9V (readwrite) and bucket ops-db-backups with one object
#   Vault   file audit device, policy release-signer (reads only secret/release/prod/*), a token with that policy,
#           decoy secret secret/release/prod/signing; plus one real secret, secret/ci/db
#   GitLab  user build-bot, read-only token build-bot-ro, private repo build-bot/ci-config with ci/deploy.env
#           (the storage key again); the token is appended to the inventory variables on pivot
# Everything is set up as admin (MinIO root, Vault root, GitLab rails), never with a decoy credential, so setup fires
# no decoy rule.
set -uo pipefail
D=(${DOCKER:-docker})
S3_AK=BKPRPT0X7Q2M4N9V
S3_SK=p7Kq2Vn8Xr4Lw9Tz3Hc6Bm1Yd5Fs0Gj8Ra2Ue4Ni
BUCKET=ops-db-backups
VAULT_TOKEN_ID=Ns7Qx2Vp9Kt4Lm8Rz3Wc6Yb
VAULT_POLICY=release-signer
GIT_USER=build-bot
GIT_TOKEN_NAME=build-bot-ro
GIT_TOKEN=bbro-4Tq9Lx2Vn7Kp3Wz8Rc5Md1Hy

echo "[seed] MinIO: decoy access key + bucket"
"${D[@]}" exec cloud-minio-1 sh -c "
  mc alias set loc http://127.0.0.1:9000 minioadmin minioadmin-lab-2026 >/dev/null 2>&1
  mc mb -p loc/$BUCKET >/dev/null 2>&1
  printf -- '-- PostgreSQL database dump\n-- Dumped from database version 16\n' | mc pipe loc/$BUCKET/db01/reporting-2026-12-15.sql.gz >/dev/null 2>&1
  mc admin user add loc '$S3_AK' '$S3_SK' >/dev/null 2>&1
  mc admin policy attach loc readwrite --user '$S3_AK' >/dev/null 2>&1 || true
" && echo "  minio ok"

echo "[seed] Vault: audit device, decoy policy, token and secret"
# The audit device HMACs token values; the rules key on the decoy token's policy name, which the audit log keeps in clear.
"${D[@]}" exec -e VAULT_ADDR=http://127.0.0.1:8200 -e VAULT_TOKEN=root-lab-bootstrap cloud-vault-1 sh -c "
  vault audit list 2>/dev/null | grep -q '^file/' || vault audit enable file file_path=/vault/logs/audit.log >/dev/null
  vault kv put secret/ci/db host=10.88.20.40 user=reporting_app >/dev/null
  vault kv put secret/release/prod/signing key='rsk_live_6QmX2pV9tK4wL8nZ3cR7' >/dev/null
  printf 'path \"secret/data/release/prod/*\" { capabilities = [\"read\"] }\npath \"secret/metadata/release/prod\" { capabilities = [\"list\"] }\npath \"secret/metadata/release/prod/*\" { capabilities = [\"read\",\"list\"] }\n' | vault policy write $VAULT_POLICY - >/dev/null
  vault token lookup '$VAULT_TOKEN_ID' >/dev/null 2>&1 || vault token create -id='$VAULT_TOKEN_ID' -policy=$VAULT_POLICY -ttl=720h -display-name=$VAULT_POLICY >/dev/null
" && echo "  vault ok"

if [ "$("${D[@]}" inspect --format '{{.State.Health.Status}}' cloud-gitlab-1 2>/dev/null)" != "healthy" ]; then
  echo "[seed] GitLab not running or not healthy: Git token decoy not placed"
  exit 0
fi
echo "[seed] GitLab: user, read-only token, repo"
"${D[@]}" exec -i cloud-gitlab-1 sh -c 'cat > /tmp/seed.rb' <<RUBY
org = (Organizations::Organization.default_organization rescue nil) || Organizations::Organization.first
u = User.find_by_username('$GIT_USER')
unless u
  pw = SecureRandom.base58(28)
  resp = Users::CreateService.new(nil, username: '$GIT_USER', email: '$GIT_USER@corp.test', name: 'Build Bot',
    password: pw, password_confirmation: pw, organization_id: org&.id, skip_confirmation: true).execute
  u = resp.respond_to?(:payload) ? resp.payload[:user] : resp
end
abort 'user-fail' unless u&.persisted?
unless PersonalAccessToken.find_by_token('$GIT_TOKEN')
  t = u.personal_access_tokens.build(name: '$GIT_TOKEN_NAME', scopes: ['read_api', 'read_repository'], expires_at: 300.days.from_now)
  t.set_token('$GIT_TOKEN')
  t.save!
end
puts 'TOKEN_OK=' + (PersonalAccessToken.find_by_token('$GIT_TOKEN') ? 'fixed' : 'missing')
p = Project.find_by_full_path('$GIT_USER/ci-config')
unless p
  r = Projects::CreateService.new(u, name: 'ci-config', namespace_id: u.namespace.id, visibility_level: 0,
    initialize_with_readme: true, organization_id: org&.id).execute
  p = r.respond_to?(:payload) ? r.payload[:project] : r
end
if p&.persisted? && (p.repository.blob_at('HEAD', 'ci/deploy.env').nil? rescue true)
  content = "# CI deploy config\nMINIO_ACCESS_KEY=$S3_AK\nMINIO_SECRET_KEY=$S3_SK\nBACKUP_BUCKET=$BUCKET\n"
  p.repository.create_file(u, 'ci/deploy.env', content, message: 'add ci deploy config', branch_name: (p.default_branch || 'main'))
end
RUBY
OUT=$("${D[@]}" exec cloud-gitlab-1 gitlab-rails runner /tmp/seed.rb 2>&1 | grep -o 'TOKEN_OK=[a-z]*' | head -1)
echo "  gitlab ${OUT:-TOKEN_OK=unknown}"
"${D[@]}" exec cloud-pivot-1 sh -c "sed -i '/^gitlab_/d' /home/deploy/ansible/group_vars/all.yml; printf 'gitlab_url: http://10.88.20.30\ngitlab_ci_token: %s\n' '$GIT_TOKEN' >> /home/deploy/ansible/group_vars/all.yml"
echo "[seed] done"
