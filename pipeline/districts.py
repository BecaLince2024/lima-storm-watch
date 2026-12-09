"""Los 50 distritos de Lima Metropolitana (43) y Callao (7).

Cada distrito tiene un punto representativo de su zona urbana principal
(no el centroide geométrico: en distritos extensos como Carabayllo o
Lurigancho-Chosica el centroide cae en cerros despoblados).
El último campo es el UBIGEO INEI, usado para unir cada distrito con su polígono.
El pipeline verifica que cada punto caiga dentro del polígono de su distrito.
"""

DISTRICTS = [
    # id, nombre, provincia, zona, lat, lon, nombre en capa de límites
    ("lima", "Lima (Cercado)", "Lima", "Lima Centro", -12.0464, -77.0428, "150101"),
    ("brena", "Breña", "Lima", "Lima Centro", -12.0594, -77.0522, "150105"),
    ("jesus-maria", "Jesús María", "Lima", "Lima Centro", -12.0764, -77.0469, "150113"),
    ("lince", "Lince", "Lima", "Lima Centro", -12.0844, -77.0336, "150116"),
    ("la-victoria", "La Victoria", "Lima", "Lima Centro", -12.0686, -77.0228, "150115"),
    ("san-luis", "San Luis", "Lima", "Lima Centro", -12.0764, -76.9958, "150134"),
    ("san-borja", "San Borja", "Lima", "Lima Centro", -12.1028, -76.9989, "150130"),
    ("san-isidro", "San Isidro", "Lima", "Lima Centro", -12.0975, -77.0364, "150131"),
    ("miraflores", "Miraflores", "Lima", "Lima Centro", -12.1211, -77.0297, "150122"),
    ("surquillo", "Surquillo", "Lima", "Lima Centro", -12.1131, -77.0144, "150141"),
    ("barranco", "Barranco", "Lima", "Lima Centro", -12.1497, -77.0211, "150104"),
    ("magdalena", "Magdalena del Mar", "Lima", "Lima Centro", -12.0911, -77.0711, "150120"),
    ("pueblo-libre", "Pueblo Libre", "Lima", "Lima Centro", -12.0747, -77.0631, "150121"),
    ("san-miguel", "San Miguel", "Lima", "Lima Centro", -12.0775, -77.0911, "150136"),
    ("surco", "Santiago de Surco", "Lima", "Lima Centro", -12.1386, -76.9933, "150140"),
    ("rimac", "Rímac", "Lima", "Lima Centro", -12.0292, -77.0378, "150128"),
    ("ancon", "Ancón", "Lima", "Lima Norte", -11.7739, -77.1756, "150102"),
    ("santa-rosa", "Santa Rosa", "Lima", "Lima Norte", -11.8061, -77.1667, "150139"),
    ("puente-piedra", "Puente Piedra", "Lima", "Lima Norte", -11.8667, -77.0750, "150125"),
    ("carabayllo", "Carabayllo", "Lima", "Lima Norte", -11.8561, -77.0322, "150106"),
    ("comas", "Comas", "Lima", "Lima Norte", -11.9333, -77.0492, "150110"),
    ("los-olivos", "Los Olivos", "Lima", "Lima Norte", -11.9681, -77.0717, "150117"),
    ("independencia", "Independencia", "Lima", "Lima Norte", -11.9939, -77.0547, "150112"),
    ("smp", "San Martín de Porres", "Lima", "Lima Norte", -12.0056, -77.0847, "150135"),
    ("sjl", "San Juan de Lurigancho", "Lima", "Lima Este", -11.9806, -77.0050, "150132"),
    ("el-agustino", "El Agustino", "Lima", "Lima Este", -12.0442, -76.9997, "150111"),
    ("santa-anita", "Santa Anita", "Lima", "Lima Este", -12.0436, -76.9711, "150137"),
    ("ate", "Ate", "Lima", "Lima Este", -12.0256, -76.9203, "150103"),
    ("la-molina", "La Molina", "Lima", "Lima Este", -12.0806, -76.9325, "150114"),
    ("chosica", "Lurigancho-Chosica", "Lima", "Lima Este", -11.9361, -76.6972, "150118"),
    ("chaclacayo", "Chaclacayo", "Lima", "Lima Este", -11.9783, -76.7700, "150107"),
    ("cieneguilla", "Cieneguilla", "Lima", "Lima Este", -12.1167, -76.8131, "150109"),
    ("chorrillos", "Chorrillos", "Lima", "Lima Sur", -12.1689, -77.0136, "150108"),
    ("sjm", "San Juan de Miraflores", "Lima", "Lima Sur", -12.1567, -76.9711, "150133"),
    ("vmt", "Villa María del Triunfo", "Lima", "Lima Sur", -12.1594, -76.9389, "150143"),
    ("ves", "Villa El Salvador", "Lima", "Lima Sur", -12.2131, -76.9358, "150142"),
    ("pachacamac", "Pachacámac", "Lima", "Lima Sur", -12.2306, -76.8597, "150123"),
    ("lurin", "Lurín", "Lima", "Lima Sur", -12.2747, -76.8706, "150119"),
    ("punta-hermosa", "Punta Hermosa", "Lima", "Lima Sur", -12.3361, -76.8231, "150126"),
    ("punta-negra", "Punta Negra", "Lima", "Lima Sur", -12.3653, -76.7958, "150127"),
    ("san-bartolo", "San Bartolo", "Lima", "Lima Sur", -12.3889, -76.7806, "150129"),
    ("santa-maria", "Santa María del Mar", "Lima", "Lima Sur", -12.4044, -76.7742, "150138"),
    ("pucusana", "Pucusana", "Lima", "Lima Sur", -12.4811, -76.7983, "150124"),
    ("callao", "Callao", "Callao", "Callao", -12.0566, -77.1181, "070101"),
    ("bellavista", "Bellavista", "Callao", "Callao", -12.0625, -77.1083, "070102"),
    ("carmen-legua", "Carmen de la Legua-Reynoso", "Callao", "Callao", -12.0431, -77.0917, "070103"),
    ("la-perla", "La Perla", "Callao", "Callao", -12.0681, -77.1194, "070104"),
    ("la-punta", "La Punta", "Callao", "Callao", -12.0722, -77.1636, "070105"),
    ("ventanilla", "Ventanilla", "Callao", "Callao", -11.8781, -77.1261, "070106"),
    ("mi-peru", "Mi Perú", "Callao", "Callao", -11.8547, -77.1250, "070107"),
]

PRIORITY = ("jesus-maria", "lince")
