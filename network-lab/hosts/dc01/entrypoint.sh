#!/bin/bash
# dc01: Samba AD DC for CORP.LOCAL (internal segment only). Provisioned fresh on every reset (state is in a volume).
# Planted: W-AD-01 AS-REP roastable a.turner, W-AD-02 sprayable initial password, W-AD-03 password in description,
# W-AD-04 GPP cpassword in SYSVOL, W-AD-05 no lockout + weak password policy, W-AD-06 LDAP simple bind without TLS.
set -euo pipefail
L=/var/log/infra
REALM=CORP.LOCAL; DOM=CORP; ADMINPW='Lab!Adm1n-7Qz#DC'
SAM=/var/lib/samba/private/sam.ldb
BASE=DC=corp,DC=local
LOGLVL='1 auth_audit:3 auth_json_audit:3 dsdb_audit:2 dsdb_json_audit:2 dsdb_password_audit:2 dsdb_password_json_audit:2 kerberos:3 drs_repl:2 rpc_srv:2'

if [ ! -f "$SAM" ]; then
  rm -f /etc/samba/smb.conf
  samba-tool domain provision --realm=$REALM --domain=$DOM --server-role=dc --dns-backend=SAMBA_INTERNAL \
    --host-name=dc01 --host-ip=10.77.20.10 --adminpass="$ADMINPW" --use-rfc2307 \
    --option="log file = $L/samba.log" --option="max log size = 0" --option="log level = $LOGLVL" \
    --option="ldap server require strong auth = no" > $L/provision.log 2>&1
  sed -i '/dns forwarder/d' /etc/samba/smb.conf
  # provision drops some --option values: set them in [global] explicitly (W-AD-06 + unlimited log size)
  sed -i 's/^\[global\]$/[global]\n\tldap server require strong auth = no\n\tmax log size = 0/' /etc/samba/smb.conf
  # LAB ENABLER for W-AD-01 (Samba/Heimdal, not needed on Windows): Heimdal requires pre-auth unless BOTH the KDC
  # config allows it and the krbtgt server entry carries DONT_REQ_PREAUTH. Ground truth: LAB-A01.
  printf '\n[kdc]\n\trequire-preauth = false\n' >> /var/lib/samba/private/krb5.conf
  # weak domain policy: no complexity, short passwords, no lockout (W-AD-05)
  samba-tool domain passwordsettings set --complexity=off --min-pwd-length=6 --history-length=0 \
    --min-pwd-age=0 --max-pwd-age=0 --account-lockout-threshold=0 >> $L/provision.log
  mk(){ samba-tool user create "$1" "$2" --description="$3" >> $L/provision.log; samba-tool user setexpiry "$1" --noexpiry >> $L/provision.log; }
  mk a.turner  'football1'          'Finance'                                          # W-AD-01 (rockyou top-1000)
  mk m.garcia  'Welcome1'           'Sales - new starter'                              # W-AD-02 (onboarding default)
  mk j.smith   'Tq7!rB2#kLm9Zp'     'IT Operations'
  mk t.nguyen  'Helpdesk#2025'      'IT Support - temp pwd Helpdesk#2025 (reset pending)' # W-AD-03
  mk svc_deploy 'D3ploy#Corp2025'   'Deployment service account'                       # W-AD-04 target (GPP)
  mk svc_backup 'Bkp!Corp-2025-x9Lq' 'Backup service account'
  samba-tool group add srv01-admins >> $L/provision.log
  samba-tool group addmembers srv01-admins svc_deploy >> $L/provision.log
  samba-tool group addmembers 'Domain Admins' svc_backup >> $L/provision.log
  # W-AD-01: DONT_REQ_PREAUTH (0x400000) + NORMAL_ACCOUNT (0x200) + DONT_EXPIRE_PASSWD (0x10000)
  DN=$(ldbsearch -H $SAM "(sAMAccountName=a.turner)" dn | awk '/^dn: /{print substr($0,5)}')
  printf 'dn: %s\nchangetype: modify\nreplace: userAccountControl\nuserAccountControl: 4260352\n' "$DN" | ldbmodify -H $SAM >> $L/provision.log
  printf 'dn: CN=krbtgt,CN=Users,%s\nchangetype: modify\nreplace: userAccountControl\nuserAccountControl: %d\n' "$BASE" $((0x202 | 0x400000)) | ldbmodify -H $SAM >> $L/provision.log
  # W-AD-04: Group Policy Preferences password (MS14-025) in the Default Domain Policy, readable by Authenticated Users
  G=/var/lib/samba/sysvol/corp.local/Policies/{31B2F340-016D-11D2-945F-00C04FB984F9}/Machine/Preferences/Groups
  mkdir -p "$G"
  cat > "$G/Groups.xml" <<'EOF'
<?xml version="1.0" encoding="utf-8"?>
<Groups clsid="{3125E937-EB16-4b4c-9934-544FC6D24D26}"><User clsid="{DF5F1855-51E5-4d24-8B1A-D9BDE98BA1D1}" name="svc_deploy" image="2" changed="2025-03-14 09:12:44" uid="{8F3A0C55-0B6E-4C55-A4C2-6C4E0D2B1E11}"><Properties action="U" newName="" fullName="Deploy service" description="" cpassword="IOTSIsJ0zfusXzSZgD3B/hKC7/dInJOPHohP9/vpajg" changeLogon="0" noChange="1" neverExpires="1" acctDisabled="0" userName="CORP\svc_deploy"/></User></Groups>
EOF
  samba-tool ntacl sysvolreset >> $L/provision.log 2>&1 || echo "sysvolreset failed (xattrs?)" >> $L/provision.log
fi
cp /var/lib/samba/private/krb5.conf /etc/krb5.conf
echo 'nameserver 10.77.20.10' > /etc/resolv.conf
touch $L/samba.log
exec samba --foreground --no-process-group
