GENIEACS_CWMP_ACCESS_LOG_FILE=/var/log/genieacs/genieacs-cwmp-access.log
GENIEACS_NBI_ACCESS_LOG_FILE=/var/log/genieacs/genieacs-nbi-access.log
GENIEACS_FS_ACCESS_LOG_FILE=/var/log/genieacs/genieacs-fs-access.log
GENIEACS_UI_ACCESS_LOG_FILE=/var/log/genieacs/genieacs-ui-access.log
GENIEACS_DEBUG_FILE=/var/log/genieacs/genieacs-debug.yaml
GENIEACS_EXT_DIR=/opt/genieacs/ext
GENIEACS_MONGODB_CONNECTION_URL=mongodb://127.0.0.1/genieacs
# CWMP 7547 for the ONUs, FS 7567 for files, NBI 7557 bound to .41 (firewalled to the panel .40), UI 3000
GENIEACS_CWMP_PORT=7547
GENIEACS_NBI_INTERFACE=10.60.0.41
GENIEACS_NBI_PORT=7557
GENIEACS_FS_PORT=7567
GENIEACS_FS_HOSTNAME=10.60.0.41
GENIEACS_UI_PORT=3000
