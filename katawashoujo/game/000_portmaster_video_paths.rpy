python early:
    import os
    import sys
    _pm_package_dir = os.path.join(renpy.config.gamedir, "portmaster-packages")
    if _pm_package_dir not in sys.path:
        sys.path.insert(0, _pm_package_dir)
