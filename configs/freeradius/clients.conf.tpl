# LAB ONLY - FreeRADIUS client: the MikroTik BNG talks RADIUS from 10.21.0.4 (rule M1 on pfSense)
client mt-bng-lab {
	ipaddr = 10.21.0.4
	secret = @@RADIUS_SECRET@@
	shortname = mt-bng
	nas_type = other
	require_message_authenticator = no
}
