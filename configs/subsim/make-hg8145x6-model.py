#!/usr/bin/env python3
"""Makes a genieacs-sim data model that *looks like* a Huawei HG8145X6-10 by changing the
identity fields of genieacs-sim's bundled Huawei TR-098 model. It is NOT a real dump of the ONT.
Fields marked VERIFY must be replaced with values read from a real ONT (GenieACS shows them
after the first real inform)."""
import csv, sys
src, dst = sys.argv[1], sys.argv[2]
override = {
    "InternetGatewayDevice.DeviceInfo.Manufacturer": "Huawei Technologies Co., Ltd",
    "InternetGatewayDevice.DeviceInfo.ManufacturerOUI": "202BC1",            # VERIFY on a real ONT
    "InternetGatewayDevice.DeviceInfo.ProductClass": "HG8145X6-10",
    "InternetGatewayDevice.DeviceInfo.ModelName": "HG8145X6-10",
    "InternetGatewayDevice.DeviceInfo.HardwareVersion": "LAB-SIM",            # VERIFY
    "InternetGatewayDevice.DeviceInfo.SoftwareVersion": "LAB-SIM-V5",          # VERIFY
    "InternetGatewayDevice.ManagementServer.PeriodicInformInterval": "300",
    # DeviceID.* is what the simulator puts in the Inform header (GenieACS device id = OUI-ProductClass-Serial)
    "DeviceID.Manufacturer": "Huawei Technologies Co., Ltd",
    "DeviceID.OUI": "202BC1",                                                 # VERIFY
    "DeviceID.ProductClass": "HG8145X6-10",
}
rows = list(csv.reader(open(src, newline="")))
hdr, body = rows[0], rows[1:]
seen = set()
for r in body:
    if r and r[0] in override:
        r[3] = override[r[0]]; seen.add(r[0])
for k, v in override.items():
    if k not in seen:
        body.append([k, "false", "false", v, "xsd:string"])
w = csv.writer(open(dst, "w", newline=""))
w.writerow(hdr); w.writerows(body)
print("wrote", dst, "with", len(body), "parameters")
