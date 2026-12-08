"""Invented names for the demo. Stems were chosen to sound plausible but made up."""

CONTRACTOR_STEMS = [
    "Arvane", "Belmarr", "Brisholm", "Calderwyn", "Corvane", "Darrowmere", "Delvanth", "Elkhaven",
    "Elmscar", "Farrowind", "Glenvarr", "Halvorne", "Ironmere", "Jessamyr", "Kelvarra", "Korrindale",
    "Larkhollow", "Lormont", "Marrowdale", "Morvanth", "Norhaven", "Northvane", "Oakvarren", "Orwyn",
    "Pellandor", "Quillmar", "Ravenmoor", "Redvarra", "Rosholm", "Saltmere", "Selvane", "Stonevarr",
    "Tamberlin", "Tarnwick", "Torvane", "Ulvarne", "Valmora", "Varrick", "Wexmoor", "Whitlarn",
    "Wolverne", "Yarrowmere", "Zenvarre", "Ashvarren", "Blackmarr", "Branvale", "Cindermere", "Coldvarr",
    "Duskholm", "Emberlyn", "Fernvarre", "Greyhollow", "Hollowmere", "Kestrelmere", "Lindarra", "Mistvane",
    "Nettlemoor", "Pinevarre", "Quarrymere", "Rimewood",
]

DESCRIPTORS = {
    "mainline": ["Pipeline Constructors", "Energy Constructors", "Mainline Contractors"],
    "facility": ["Industrial Constructors", "Facility Construction", "Process Constructors"],
    "hdd": ["Directional Drilling", "Trenchless", "HDD Services"],
    "hottap": ["Pressure Services", "Hot Tap Services", "Line Intervention"],
    "electrical": ["Electrical Contractors", "Power & Controls", "Electric"],
    "commissioning": ["Commissioning Services", "Startup Services"],
    "integrity": ["Integrity Services", "Excavating", "Hydrovac & Integrity"],
    "civil": ["Civil Works", "Geotechnical Contractors", "Earthworks"],
    "tank": ["Tank Services", "Industrial Coatings", "Tank & Vessel", "Industrial Cleaning"],
    "general": ["General Contractors", "Field Services"],
}

SUFFIXES = ["Ltd.", "Inc.", "Corp.", "LP"]

PROJECT_CODENAMES = [
    "Aurora", "Basalt", "Cedar", "Driftwood", "Ember", "Fjord", "Glacier", "Harrier", "Ironwood",
    "Juniper", "Kestrel", "Larch", "Meridian", "Nimbus", "Obsidian", "Prairie", "Quartz", "Ridgeline",
    "Sable", "Tamarack", "Umber", "Vireo", "Willow", "Yarrow", "Zephyr", "Alder", "Bramble", "Cobalt",
    "Dunlin", "Equinox", "Foxglove", "Granite", "Heron", "Indigo", "Jasper", "Kingfisher",
]

# (id, name, region, tanks, latitude, longitude): made-up terminals at made-up points near their region's map point
TERMINALS = [
    ("TRM-01", "Quillmoor Terminal", "AB", 18, 53.9, -112.4),
    ("TRM-02", "Ravenstone Terminal", "AB", 12, 52.4, -113.9),
    ("TRM-03", "Elkhollow Terminal", "SK", 10, 50.7, -104.9),
    ("TRM-04", "Marrowfield Terminal", "MB", 9, 49.6, -99.4),
    ("TRM-05", "Lindenmere Terminal", "ON", 8, 43.6, -81.3),
    ("TRM-06", "Saltreach Terminal", "GC", 14, 30.1, -95.3),
]

OEMS = {
    "Line pipe": ["Varnholt Tube Mills", "Orsk Line Pipe Co."],
    "Mainline valves": ["Delmarr Valve Works", "Quent Flow Controls"],
    "Station valves": ["Delmarr Valve Works", "Quent Flow Controls"],
    "Pump packages": ["Halbrook Rotating Equipment", "Torsk Pumps"],
    "Hot tap & stopple fittings": ["Kerrow Fittings", "Ulmo Pressure Products"],
    "Switchgear": ["Brennick Electric Systems", "Aldmoor Power Products"],
    "Power transformer": ["Calloway-Sten Transformers", "Ivermark Power"],
    "Motor control centres": ["Brennick Electric Systems", "Aldmoor Power Products"],
    "Product pipe": ["Varnholt Tube Mills", "Orsk Line Pipe Co."],
}
