# Copyright 2026 VentorTech OU
# See LICENSE file for full copyright and licensing details.


def migrate(cr, version):
    cr.execute("""
        ALTER TABLE printnode_scales
        DROP CONSTRAINT IF EXISTS printnode_scales_unique_scales
    """)
